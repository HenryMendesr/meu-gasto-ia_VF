import math
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src import cards, finance_rules, fixed_expenses, future, investments, recurring, storage

TODAY = date(2026, 12, 17)
WINDOW = [future.shift('2026-12', step) for step in range(-12, 0)]   # 2025-12 .. 2026-11
HORIZON = [future.shift('2026-12', step) for step in range(1, 13)]   # 2027-01 .. 2027-12


def annual_cdi(percent_of_cdi, cdi):
    daily = (1 + cdi / 100) ** (1 / 252) - 1
    return (1 + daily * percent_of_cdi / 100) ** 252 - 1


class FutureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.patches = [patch.object(storage, 'DATABASE', root / 'test.db'), patch.object(storage, 'BACKUPS', root / 'backups'),
                        patch.object(investments, 'investment_today', return_value=TODAY)]
        for mock in self.patches:
            mock.start()
        storage.initialize()
        investments.set_cash_balance({'amount': 90000})

    def tearDown(self):
        for mock in reversed(self.patches):
            mock.stop()
        self.temp.cleanup()

    # ---- dados de apoio
    def spend(self, month, amount, where='Mercado', payment='Pix', day=10, **extra):
        return storage.add_expense({'date': f'{month}-{day:02d}', 'amount': amount, 'where': where, 'category': 'Mercado',
                                    'payment': payment, 'description': '', **extra})

    def steady_year(self, amount=1000, income=5000, months=WINDOW):
        """Cada mês: dois lançamentos que somam ``amount`` e uma renda confirmada."""
        for month in months:
            self.spend(month, amount * 0.6, where='Supermercado')
            self.spend(month, amount * 0.4, where='Padaria', day=20)
            if income:
                storage.set_income({'month': month, 'cash': income, 'voucher': 0, 'payday': 5, 'source': 'Empresa', 'confirmed': True})

    def fixed_income(self, **changes):
        item = {'type': 'Renda fixa', 'name': 'CDB Banco X', 'institution': 'Banco X', 'amount_invested': 10000,
                'application_date': '2026-06-17', 'profitability_type': 'CDI', 'contracted_rate': 110, 'cdi_rate': 12,
                'rate_period': 'year', 'valuation_mode': 'automatic'}
        return investments.create_investment({**item, **changes})

    def daily(self, result):
        return [month['expenses']['daily'] for month in result['months']]

    # ---- média e mês a mês
    def test_last_year_average_is_pasted_on_the_next_twelve_months(self):
        self.steady_year()
        result = future.project()
        self.assertEqual(HORIZON, [month['month'] for month in result['months']])
        for month in result['months']:
            self.assertEqual(1000, month['expenses']['daily'])
            self.assertEqual(5000, month['income'])
            self.assertEqual(4000, month['balance'])
            self.assertEqual('average', month['income_source'])
        self.assertEqual(60000, result['totals']['income'])
        self.assertEqual(12000, result['totals']['expenses']['total'])
        self.assertEqual(48000, result['totals']['balance'])
        self.assertEqual(4000, result['monthly_average']['balance'])
        self.assertEqual(12000, result['last_year']['expenses'])
        self.assertEqual(12, result['basis']['months_with_expenses'])
        self.assertEqual([], [w for w in result['warnings'] if w['code'] in {'short_history', 'very_short_history', 'no_history'}])

    def test_current_month_is_still_open_and_stays_out_of_the_average(self):
        self.steady_year()
        self.spend('2026-12', 9999, where='Compra grande', day=3)
        self.assertEqual([1000] * 12, self.daily(future.project()))

    def test_month_by_month_copies_the_same_month_and_falls_back_to_the_average(self):
        self.steady_year()
        self.spend('2026-07', 2000, where='Viagem', day=15)
        by_month = future.project(mode='same_month')
        values = dict(zip(HORIZON, self.daily(by_month)))
        self.assertEqual(3000, values['2027-07'])
        self.assertEqual(1000, values['2027-06'])
        # dezembro de 2027 teria como base o mês atual, que está aberto
        self.assertEqual(round((11 * 1000 + 3000) / 12, 2), values['2027-12'])
        self.assertIn('same_month_fallback', [w['code'] for w in by_month['warnings']])
        averaged = self.daily(future.project())
        self.assertEqual([round((11 * 1000 + 3000) / 12, 2)] * 12, averaged)

    def test_short_history_averages_only_months_with_entries(self):
        self.steady_year(months=WINDOW[-4:])
        result = future.project()
        self.assertEqual([1000] * 12, self.daily(result))
        self.assertEqual(4, result['basis']['months_with_expenses'])
        self.assertIn('short_history', [w['code'] for w in result['warnings']])

    def test_voucher_stays_out_of_the_cash_projection(self):
        self.steady_year()
        for month in WINDOW:
            self.spend(month, 500, where='Restaurante', payment='Voucher', day=12)
        self.assertEqual([1000] * 12, self.daily(future.project()))

    # ---- contas fixas, dívidas, parcelas
    def test_fixed_expense_counts_once_even_if_it_was_typed_by_hand_before(self):
        self.steady_year()
        for month in WINDOW[:6]:
            self.spend(month, 1500, where='Aluguel', day=5)
        fixed_expenses.save({'from_month': '2026-06', 'name': 'Aluguel', 'amount': 1500, 'day': 5, 'category': 'Contas', 'payment': 'Pix'})
        result = future.project()
        for month in result['months']:
            self.assertEqual(1500, month['expenses']['fixed'])
            self.assertEqual(1000, month['expenses']['daily'])
            self.assertEqual(2500, month['expenses']['total'])
        self.assertIn('fixed_duplicates', [w['code'] for w in result['warnings']])

    def test_loan_installments_follow_the_calendar_and_end(self):
        self.steady_year()
        storage.add_expense({'date': '2026-10-01', 'amount': 1000, 'where': 'Banco', 'category': 'Contas', 'payment': 'Pix',
                             'description': '', 'financing_kind': 'loan', 'debt_type': 'Pessoal', 'debt_entry': True,
                             'installment': True, 'installment_count': 12, 'interest_rate': 2.5, 'first_charge_date': '2026-11-01'})
        result = future.project()
        debts = [month['expenses']['debts'] for month in result['months']]
        self.assertTrue(all(value > 0 for value in debts[:10]), debts)   # jan a out/2027
        self.assertEqual([0, 0], debts[10:])
        self.assertLess(max(debts[:10]) - min(debts[:10]), 0.1)          # parcelas iguais, salvo centavos da última
        self.assertEqual([1000] * 12, self.daily(result))                # parcelas não entram na média

    def test_card_installments_use_the_larger_of_known_and_average(self):
        self.steady_year()
        card = recurring.save_card({'name': 'Cartão A', 'due_day': 10, 'closing_day': 3})
        cards.purchase({'date': '2026-03-05', 'amount': 600, 'where': 'Loja', 'category': 'Compras', 'installments': 1,
                        'card_id': card['id'], 'first_invoice_month': '2026-04'})
        cards.purchase({'date': '2026-11-20', 'amount': 1200, 'where': 'TV', 'category': 'Compras', 'installments': 6,
                        'card_id': card['id'], 'first_invoice_month': '2026-12'})
        result = future.project()
        installments = dict(zip(HORIZON, [month['expenses']['installments'] for month in result['months']]))
        # TV: parcelas de 200 de dez/2026 a mai/2027. Média do ano: 600 em abr/2026 -> 50 por mês.
        for month in HORIZON[:5]:
            self.assertEqual(200, installments[month], month)
        for month in HORIZON[5:]:
            self.assertEqual(50, installments[month], month)
        self.assertEqual([1000] * 12, self.daily(result))

    def test_scheduled_pix_in_the_future_counts_when_larger_than_the_average(self):
        self.steady_year()
        self.spend('2027-03', 3000, where='IPVA', day=15, scheduled=True, scheduled_date='2027-03-15')
        values = dict(zip(HORIZON, self.daily(future.project())))
        self.assertEqual(3000, values['2027-03'])
        self.assertEqual(1000, values['2027-04'])

    def test_projection_matches_the_home_screen_definition_of_monthly_spending(self):
        rows = [
            {'id': 1, 'date': '2026-11-05', 'amount': 100.10, 'payment': 'Pix', 'finance': {}},
            {'id': 2, 'date': '2026-11-06', 'amount': 50, 'payment': 'Voucher', 'finance': {}},
            {'id': 3, 'date': '2026-11-20', 'amount': 300.55, 'payment': 'Pix', 'finance': {'financing_kind': 'loan', 'paid': True, 'paid_date': '2026-12-02'}},
            {'id': 4, 'date': '2026-12-10', 'amount': 80, 'payment': 'Pix', 'finance': {'fixed_expense_id': 'x', 'paid': True, 'paid_date': '2026-11-28'}},
            {'id': 'card:z:1', 'date': '2026-11-10', 'amount': 33.33, 'payment': 'Crédito', 'finance': {'card_purchase_id': 'z'}},
        ]
        for month in ('2026-11', '2026-12'):
            self.assertAlmostEqual(finance_rules.projected_expenses(rows, month), future.month_spending(rows, month), places=2)

    # ---- renda
    def test_scheduled_salary_beats_the_average(self):
        self.steady_year(income=4000)
        recurring.save_plan({'enabled': True, 'start_month': '2026-12', 'source': 'Empresa',
                             'payments': [{'day': 5, 'amount': 3000}, {'day': 20, 'amount': 2000}]})
        result = future.project()
        for month in result['months']:
            self.assertEqual(5000, month['income'])
            self.assertEqual('scheduled', month['income_source'])

    def test_income_average_ignores_months_without_income(self):
        for month in WINDOW:
            self.spend(month, 100, where='Mercado A')
        for month in WINDOW[:3]:
            storage.set_income({'month': month, 'cash': 6000, 'voucher': 0, 'payday': 5, 'source': 'Empresa', 'confirmed': True})
        result = future.project()
        self.assertEqual(6000, result['months'][0]['income'])
        self.assertIn('partial_income', [w['code'] for w in result['warnings']])

    def test_salary_raise_starts_in_the_chosen_month_and_inflation_compounds(self):
        self.steady_year()
        result = future.project(salary_raise=10, raise_from='2027-07', inflation=12)
        incomes = [month['income'] for month in result['months']]
        self.assertEqual([5000] * 6 + [5500] * 6, incomes)
        daily = self.daily(result)
        self.assertAlmostEqual(1000 * 1.12 ** (1 / 12), daily[0], places=2)
        self.assertAlmostEqual(1000 * 1.12 ** (6 / 12), daily[5], places=2)
        self.assertAlmostEqual(1120, daily[11], places=2)

    def test_invalid_settings_are_rejected(self):
        self.steady_year()
        for kwargs in ({'mode': 'x'}, {'salary_raise': -1}, {'salary_raise': 101}, {'inflation': 'abc'},
                       {'inflation': float('nan')}, {'raise_from': '2026-12'}, {'raise_from': '2028-01'}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                future.project(**kwargs)

    # ---- renda fixa
    def test_cdi_yield_uses_the_saved_rate_and_matches_an_independent_calculation(self):
        self.steady_year()
        self.fixed_income()
        result = future.project(surplus_rate=0)
        annual = annual_cdi(110, 12)
        now = 10000 * (1 + annual) ** ((TODAY - date(2026, 6, 17)).days / 365)
        end = 10000 * (1 + annual) ** ((date(2027, 12, 31) - date(2026, 6, 17)).days / 365)
        item = result['investments'][0]
        self.assertAlmostEqual(now, item['value_now'], places=1)
        self.assertAlmostEqual(end, item['value_end'], places=1)
        self.assertAlmostEqual(end - now, result['totals']['yield_gross'], delta=0.1)
        # IR regressivo no resgate: hoje 183 dias (20%), no fim 562 dias (17,5%)
        tax_end, tax_now = (end - 10000) * .175, (now - 10000) * .20
        self.assertAlmostEqual(end - now - (tax_end - tax_now), item['yield_net'], delta=0.1)
        self.assertAlmostEqual(now - tax_now, item['net_now'], delta=0.1)
        self.assertAlmostEqual(end - tax_end, item['net_end'], delta=0.1)
        self.assertEqual('110% do CDI', item['rate'])
        # patrimônio líquido de resgate: caixa 90.000 - 10.000 aplicados + valor da aplicação depois do IR
        self.assertAlmostEqual(now - tax_now + 80000, result['totals']['wealth_start'], delta=0.1)
        self.assertAlmostEqual(end - tax_end + 80000 + result['totals']['balance'], result['totals']['wealth_end'], delta=0.2)
        self.assertAlmostEqual(result['totals']['wealth_start'] + result['totals']['balance'] + result['totals']['yield_net'],
                               result['totals']['wealth_end'], delta=0.02)
        self.assertAlmostEqual(result['totals']['yield_gross'] - result['totals']['yield_net'], result['totals']['tax_on_yield'], delta=0.01)
        self.assertIn('cdi_constant', [w['code'] for w in result['warnings']])
        self.assertEqual(12, len([m for m in result['months'] if m['yield'] > 0]))

    def test_surplus_compounds_at_the_cdi_with_regressive_tax(self):
        self.steady_year()
        self.fixed_income()
        result = future.project()
        ends = [future.month_end(month) for month in HORIZON]
        gross = net = 0.0
        for end in ends[:-1]:                       # 4.000 aplicados no fim de cada mês, rendendo até dez/2027
            days = (ends[-1] - end).days
            gain = 4000 * (1.12 ** (days / 365) - 1)
            gross += gain
            net += gain * (1 - future.tax_rate(days))
        self.assertAlmostEqual(gross, result['totals']['yield_surplus'], delta=0.2)
        self.assertAlmostEqual(0, result['months'][0]['yield_surplus'])          # a sobra de jan só rende a partir de fev
        self.assertAlmostEqual(4000 * 12 + gross, result['totals']['surplus_end'], delta=0.2)
        fixed = future.project(surplus_rate=0)['totals']
        self.assertAlmostEqual(fixed['yield_gross'] + gross, result['totals']['yield_gross'], delta=0.3)
        self.assertAlmostEqual(result['totals']['yield_fixed'], fixed['yield_gross'], delta=0.01)
        self.assertAlmostEqual(fixed['yield_net'] + net, result['totals']['yield_net'], delta=0.3)
        self.assertAlmostEqual(result['totals']['wealth_start'] + result['totals']['balance'] + result['totals']['yield_net'],
                               result['totals']['wealth_end'], delta=0.02)
        self.assertEqual(result['totals']['yield_gross'], round(sum(month['yield'] for month in result['months']), 2))
        self.assertAlmostEqual(result['totals']['yield_net'], sum(month['yield_net'] for month in result['months']), delta=0.05)
        self.assertIn('surplus_yield', [w['code'] for w in result['warnings']])

    def test_surplus_rate_scales_zero_turns_off_and_needs_a_cdi_reference(self):
        self.steady_year()
        self.fixed_income()
        full, half, off = (future.project(surplus_rate=rate)['totals']['yield_surplus'] for rate in (100, 50, 0))
        self.assertEqual(0, off)
        self.assertTrue(half < full * .6 and half > full * .4, (half, full))
        self.assertEqual(100, future.project()['settings']['surplus_rate'])
        for bad in (-1, 201, 'x', float('inf')):
            with self.assertRaises(ValueError, msg=str(bad)):
                future.project(surplus_rate=bad)
        other = future.project(surplus_rate=110)
        self.assertGreater(other['totals']['yield_surplus'], full)

    def test_surplus_without_a_cdi_reference_stays_idle_and_says_so(self):
        self.steady_year()
        self.fixed_income(name='CDB sem CDI', cdi_rate=None)
        result = future.project()
        self.assertEqual(0, result['totals']['yield_surplus'])
        self.assertIn('surplus_no_cdi', [w['code'] for w in result['warnings']])

    def test_deficit_months_never_earn_on_the_surplus(self):
        self.steady_year(amount=1000, income=800)
        self.fixed_income()
        result = future.project()
        self.assertEqual(0, result['totals']['yield_surplus'])
        self.assertEqual(0, result['totals']['surplus_end'])

    def test_withdrawal_takes_the_same_share_of_every_lot(self):
        pool = future.Surplus(.12, date(2026, 12, 31))
        pool.apply(1000, date(2026, 12, 31))
        pool.apply(1000, date(2027, 1, 31))
        before = pool.balance(date(2027, 2, 28))
        pool.apply(-before / 2, date(2027, 2, 28))
        self.assertAlmostEqual(before / 2, pool.balance(date(2027, 2, 28)), places=6)
        pool.apply(-before * 10, date(2027, 2, 28))
        self.assertEqual(0, pool.balance(date(2027, 2, 28)))

    def test_redemption_tax_adds_iof_in_the_first_thirty_days(self):
        self.assertEqual(0.0, future.redemption_tax(0, 10))
        self.assertAlmostEqual(100 * .96 + (100 - 96) * .225, future.redemption_tax(100, 1))
        self.assertAlmostEqual(100 * .30 + 70 * .225, future.redemption_tax(100, 21))
        self.assertAlmostEqual(100 * .225, future.redemption_tax(100, 30))
        self.assertAlmostEqual(100 * .15, future.redemption_tax(100, 800))
        self.assertEqual(0.0, future.redemption_tax(-50, 5))

    def test_registered_investments_get_the_same_outlook_and_totals(self):
        self.fixed_income()
        self.fixed_income(name='LCI Banco Y', institution='Banco Y', amount_invested=5000, contracted_rate=95)
        self.fixed_income(name='Saldo manual', profitability_type='Outro', contracted_rate=1, valuation_mode='manual',
                          current_value_manual=3000, current_value_date='2026-12-01')
        self.fixed_income(name='CDB sem CDI', cdi_rate=None)
        result = future.portfolio_outlook(cdi_fetcher=lambda: {'rate': 14.9, 'source': 'Banco Central'})
        names = [item['name'] for item in result['items']]
        self.assertEqual(['CDB Banco X', 'LCI Banco Y', 'CDB sem CDI'], names)
        self.assertEqual(['Saldo manual'], [item['name'] for item in result['skipped']])
        first = result['items'][0]
        single = future.outlook({'name': 'CDB Banco X', 'institution': 'Banco X', 'amount_invested': 10000, 'application_date': '2026-06-17',
                                 'profitability_type': 'CDI', 'contracted_rate': 110, 'cdi_rate': 12, 'valuation_mode': 'automatic'})
        self.assertEqual(single['rows'], first['rows'])
        fetched = result['items'][2]                     # sem CDI salvo: usa o CDI de hoje, sem gravar
        self.assertEqual('Banco Central', fetched['cdi_source'])
        self.assertEqual(14.9, fetched['cdi_rate'])
        self.assertIsNone(next(item for item in investments.load_store(None)['investments'] if item['name'] == 'CDB sem CDI').get('cdi_rate'))
        for index, total in enumerate(result['totals']):
            self.assertAlmostEqual(sum(item['rows'][index]['net'] for item in result['items']), total['net'], delta=0.02)
            self.assertAlmostEqual(sum(item['rows'][index]['tax'] for item in result['items']), total['tax'], delta=0.02)
        self.assertEqual([1, 3, 5, 10], result['years'])
        self.assertAlmostEqual(25000, result['principal'])
        with self.assertRaises(ValueError):
            future.portfolio_outlook(years=[0])

    def test_registered_investment_curve_runs_from_today_to_the_term(self):
        self.fixed_income()
        for years in (1, 5, 30):
            item = future.portfolio_outlook(years=[years])['items'][0]
            curve, row = item['curve'], item['rows'][0]
            self.assertLessEqual(len(curve), 62)
            self.assertEqual(TODAY.isoformat(), curve[0]['date'])
            self.assertEqual(item['today']['gross'], curve[0]['gross'])
            self.assertEqual(row['date'], curve[-1]['date'])
            self.assertEqual((row['gross'], row['net']), (curve[-1]['gross'], curve[-1]['net']))
            self.assertEqual(sorted(point['date'] for point in curve), [point['date'] for point in curve])
            self.assertTrue(all(b['gross'] >= a['gross'] for a, b in zip(curve, curve[1:])))
        self.assertEqual(date(2027, 2, 28), future.add_months(date(2026, 12, 31), 2))
        self.assertEqual(date(2028, 2, 29), future.add_months(date(2026, 12, 29), 14))

    def test_failed_cdi_lookup_lists_the_item_as_skipped(self):
        self.fixed_income(cdi_rate=None)
        def broken():
            raise OSError('sem rede')
        result = future.portfolio_outlook(cdi_fetcher=broken)
        self.assertEqual([], result['items'])
        self.assertIn('CDI', result['skipped'][0]['reason'])

    def test_partial_redemptions_shrink_the_projection(self):
        item = investments.normalize_payload({'type': 'Renda fixa', 'name': 'CDB', 'institution': 'Banco', 'amount_invested': 10000,
                                              'application_date': '2026-06-17', 'profitability_type': 'Prefixado', 'contracted_rate': 12,
                                              'valuation_mode': 'automatic'})
        full = future.outlook_item(item, [5])
        item['redemptions'] = [{'date': '2026-10-01', 'fraction': .5, 'principal': 5000, 'net': 5300, 'reversed': False}]
        half = future.outlook_item(item, [5])
        self.assertEqual(5000, half['principal'])
        self.assertAlmostEqual(full['rows'][0]['gross'] / 2, half['rows'][0]['gross'], delta=0.02)
        self.assertAlmostEqual(full['rows'][0]['tax'] / 2, half['rows'][0]['tax'], delta=0.02)
        item['redemptions'][0]['fraction'] = 1
        self.assertIsNone(future.outlook_item(item, [5]))

    def test_lci_by_name_is_tax_exempt(self):
        self.steady_year()
        self.fixed_income(name='LCI Banco Y', institution='Banco Y')
        item = future.project()['investments'][0]
        self.assertEqual(item['yield_gross'], item['yield_net'])
        self.assertIn('isento', item['tax_note'])

    def test_yield_stops_at_maturity(self):
        self.steady_year()
        self.fixed_income(name='CDB Prefixado', profitability_type='Prefixado', contracted_rate=12, cdi_rate=None,
                          application_date='2026-01-01', maturity_date='2027-03-31')
        result = future.project()
        item = result['investments'][0]
        self.assertTrue(item['matures_in_horizon'])
        self.assertFalse(item['matured'])
        gains = [month['yield'] for month in result['months']]
        self.assertTrue(all(value > 0 for value in gains[:3]), gains)
        self.assertEqual([0] * 9, gains[3:])
        expected = 10000 * 1.12 ** ((date(2027, 3, 31) - date(2026, 1, 1)).days / 365)
        self.assertAlmostEqual(expected, item['value_end'], delta=0.1)

    def test_investments_without_a_reference_rate_or_with_manual_balance_are_listed_not_projected(self):
        self.steady_year()
        self.fixed_income(name='CDB sem CDI', cdi_rate=None)
        self.fixed_income(name='Cofrinho', profitability_type='Outro', contracted_rate=1, valuation_mode='manual', current_value_manual=10500,
                          current_value_date='2026-12-01')
        result = future.project()
        self.assertEqual([], result['investments'])
        self.assertEqual({'CDB sem CDI', 'Cofrinho'}, {item['name'] for item in result['skipped_investments']})
        self.assertEqual(0, result['totals']['yield_gross'])
        self.assertNotIn('cdi_constant', [w['code'] for w in result['warnings']])

    def test_variable_income_stays_flat(self):
        self.steady_year()
        investments.create_investment({'type': 'Ações', 'symbol': 'PETR4', 'quantity': 100, 'average_price': 30,
                                       'purchase_date': '2026-05-02', 'current_price': 36.4})
        result = future.project()
        self.assertEqual(3640, result['totals']['held_variable'])
        self.assertEqual(90000 - 3000 + 3640, result['totals']['wealth_start'])
        self.assertIn('variable_flat', [w['code'] for w in result['warnings']])

    # ---- conta nova
    def test_new_account_shows_only_what_is_registered(self):
        self.fixed_income()
        result = future.project()
        self.assertEqual('ok', result['status'])
        self.assertIn('no_history', [w['code'] for w in result['warnings']])
        self.assertIn('no_income', [w['code'] for w in result['warnings']])
        self.assertEqual(0, result['totals']['income'])
        self.assertEqual(0, result['totals']['expenses']['total'])
        self.assertEqual(12, len(result['months']))
        self.assertGreater(result['totals']['yield_gross'], 0)

    def test_deficit_months_are_reported(self):
        self.steady_year(amount=1000, income=800)
        result = future.project()
        warning = next(w for w in result['warnings'] if w['code'] == 'deficit')
        self.assertEqual(HORIZON, warning['months'])


class OutlookTests(unittest.TestCase):
    def setUp(self):
        self.mock = patch.object(investments, 'investment_today', return_value=TODAY)
        self.mock.start()

    def tearDown(self):
        self.mock.stop()

    def form(self, **changes):
        base = {'name': 'CDB Banco X', 'institution': 'Banco X', 'amount_invested': 10000, 'application_date': '2026-12-17',
                'profitability_type': 'CDI', 'contracted_rate': 110, 'cdi_rate': 14.9, 'valuation_mode': 'automatic'}
        return {**base, **changes}

    def test_five_years_with_the_current_cdi_matches_the_compound_formula(self):
        result = future.outlook(self.form())
        annual = annual_cdi(110, 14.9)
        self.assertAlmostEqual(annual * 100, result['annual_rate'], places=3)
        by_year = {row['years']: row for row in result['rows']}
        self.assertEqual([1, 3, 5, 10], list(by_year))
        for years in (1, 3, 5, 10):
            gross = 10000 * (1 + annual) ** (((date(2026 + years, 12, 17) - TODAY).days) / 365)
            days = (date(2026 + years, 12, 17) - TODAY).days
            tax = (gross - 10000) * future.tax_rate(days)
            self.assertAlmostEqual(gross, by_year[years]['gross'], delta=0.02)
            self.assertAlmostEqual(tax, by_year[years]['tax'], delta=0.02)
            self.assertAlmostEqual(gross - tax, by_year[years]['net'], delta=0.02)
        self.assertEqual(.15, future.tax_rate(1826))
        self.assertAlmostEqual(by_year[5]['gross'] - 10000, by_year[5]['gain_gross'], delta=0.01)
        self.assertIn('CDI', result['notes'][0])
        self.assertIsNone(result['maturity'])

    def test_missing_cdi_is_fetched_and_reported(self):
        result = future.outlook(self.form(cdi_rate=None), cdi_fetcher=lambda: {'rate': 10.5, 'source': 'Banco Central do Brasil — SGS 12'})
        self.assertEqual(10.5, result['cdi_rate'])
        self.assertEqual('Banco Central do Brasil — SGS 12', result['cdi_source'])
        self.assertAlmostEqual(annual_cdi(110, 10.5) * 100, result['annual_rate'], places=3)

    def test_failed_cdi_lookup_asks_for_the_rate(self):
        def broken():
            raise OSError('sem rede')
        with self.assertRaisesRegex(ValueError, 'Informe o CDI'):
            future.outlook(self.form(cdi_rate=None), cdi_fetcher=broken)

    def test_past_application_counts_the_term_from_today(self):
        result = future.outlook(self.form(application_date='2026-06-17', profitability_type='Prefixado', contracted_rate=12, cdi_rate=None))
        row = next(item for item in result['rows'] if item['years'] == 5)
        self.assertEqual('2031-12-17', row['date'])
        self.assertAlmostEqual(10000 * 1.12 ** ((date(2031, 12, 17) - date(2026, 6, 17)).days / 365), row['gross'], delta=0.02)
        self.assertAlmostEqual(10000 * 1.12 ** ((TODAY - date(2026, 6, 17)).days / 365), result['today']['gross'], delta=0.02)

    def test_future_application_counts_the_term_from_its_start(self):
        result = future.outlook(self.form(application_date='2027-03-01'))
        self.assertEqual('2032-03-01', next(item for item in result['rows'] if item['years'] == 5)['date'])
        self.assertIsNone(result['today'])

    def test_maturity_stops_the_yield_and_is_listed(self):
        result = future.outlook(self.form(profitability_type='Prefixado', contracted_rate=12, cdi_rate=None, maturity_date='2028-12-17'))
        by_year = {row['years']: row for row in result['rows']}
        self.assertFalse(by_year[1]['matured'])
        self.assertTrue(by_year[3]['matured'] and by_year[10]['matured'])
        self.assertEqual(by_year[3]['gross'], by_year[10]['gross'])
        self.assertEqual(by_year[3]['net'], by_year[10]['net'])
        self.assertAlmostEqual(10000 * 1.12 ** ((date(2028, 12, 17) - TODAY).days / 365), result['maturity']['gross'], delta=0.02)
        self.assertEqual(result['maturity']['net'], by_year[3]['net'])
        self.assertIn('não considero reinvestimento', ' '.join(result['notes']))

    def test_lci_is_exempt_and_custom_years_are_accepted(self):
        result = future.outlook(self.form(name='LCI Banco Y'), years=[5, 2, 5, 20])
        self.assertEqual([2, 5, 20], [row['years'] for row in result['rows']])
        self.assertTrue(result['exempt'])
        self.assertTrue(all(row['tax'] == 0 and row['net'] == row['gross'] for row in result['rows']))

    def test_invalid_requests_are_rejected(self):
        for kwargs in ({'years': [0]}, {'years': [51]}, {'years': 'x'}, {'years': list(range(1, 10))}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                future.outlook(self.form(), **kwargs)
        with self.assertRaisesRegex(ValueError, 'Saldo manual'):
            future.outlook(self.form(application_date='2026-06-17', valuation_mode='manual', current_value_manual=10500, current_value_date='2026-12-01'))
        with self.assertRaisesRegex(ValueError, 'IPCA'):
            future.outlook(self.form(profitability_type='IPCA + taxa', contracted_rate=6, cdi_rate=None))
        with self.assertRaises(ValueError):
            future.outlook(self.form(amount_invested=0))
        with self.assertRaises(ValueError):
            future.outlook('texto')


class CalculatorTests(unittest.TestCase):
    def run_calc(self, **changes):
        base = {'initial': 1000, 'monthly': 0, 'years': 1, 'rate_kind': 'year', 'rate': 12, 'tax': 'exempt'}
        return future.calculator({**base, **changes})

    def test_initial_amount_alone_compounds_to_the_annual_rate(self):
        summary = self.run_calc()['summary']
        self.assertEqual(1000, summary['invested'])
        self.assertAlmostEqual(1120, summary['gross'], places=2)
        self.assertEqual(summary['gross'], summary['net'])
        self.assertAlmostEqual(120, summary['gain_net'], places=2)
        self.assertAlmostEqual(12, summary['annual_rate'], places=4)

    def test_monthly_contributions_match_the_annuity_formula(self):
        step = 1.12 ** (1 / 12)
        for timing, factor in (('end', 1), ('start', step)):
            summary = self.run_calc(initial=0, monthly=500, years=10, timing=timing)['summary']
            expected = 500 * (step ** 120 - 1) / (step - 1) * factor
            self.assertAlmostEqual(expected, summary['gross'], delta=0.05, msg=timing)
            self.assertEqual(60000, summary['invested'])

    def test_contribution_growth_steps_up_once_a_year(self):
        summary = self.run_calc(initial=0, monthly=100, years=3, rate=0, growth=0, contribution_growth=10)['summary']
        self.assertEqual(round(12 * 100 + 12 * 110 + 12 * 121, 2), summary['invested'])
        self.assertEqual(summary['invested'], summary['gross'])
        self.assertEqual(121, summary['final_contribution'])

    def test_monthly_and_cdi_rates_convert_to_the_annual_equivalent(self):
        month = self.run_calc(rate_kind='month', rate=1)['summary']
        self.assertAlmostEqual(1000 * 1.01 ** 12, month['gross'], places=2)
        cdi = self.run_calc(rate_kind='cdi', rate=110, cdi=14.9)['summary']
        self.assertAlmostEqual(annual_cdi(110, 14.9) * 100, cdi['annual_rate'], places=3)
        fetched = future.calculator({'initial': 1000, 'years': 1, 'rate_kind': 'cdi', 'rate': 100, 'tax': 'exempt'},
                                    cdi_fetcher=lambda: {'rate': 10, 'source': 'Banco Central'})
        self.assertEqual((10, 'Banco Central'), (fetched['cdi_rate'], fetched['cdi_source']))
        self.assertAlmostEqual(10, fetched['summary']['annual_rate'], places=3)

    def test_regressive_tax_uses_the_age_of_each_contribution(self):
        single = self.run_calc(tax='regressive')['summary']
        self.assertAlmostEqual(120 * .175, single['tax'], places=2)                 # 365 dias: 17,5%
        self.assertAlmostEqual(1120 - 120 * .175, single['net'], places=2)
        mixed = self.run_calc(initial=0, monthly=1000, years=3, tax='regressive')
        step = 1.12 ** (1 / 12)
        expected = sum(max(0, 1000 * step ** (36 - month) - 1000) * future.tax_rate(round((36 - month) * 365 / 12)) for month in range(1, 37))
        self.assertAlmostEqual(expected, mixed['summary']['tax'], delta=0.05)
        self.assertGreater(mixed['summary']['tax'], 0)

    def test_yearly_rows_points_and_real_value(self):
        result = self.run_calc(initial=1000, monthly=200, years=5, extra_months=3, inflation=5, tax='regressive')
        self.assertEqual([1, 2, 3, 4, 5, 63 / 12], [row['year'] for row in result['yearly']])
        self.assertEqual(0, result['points'][0]['month'])
        self.assertEqual(63, result['points'][-1]['month'])
        self.assertLessEqual(len(result['points']), 125)
        self.assertEqual(result['summary']['net'], result['yearly'][-1]['net'])
        self.assertAlmostEqual(result['summary']['net'] / 1.05 ** (63 / 12), result['summary']['real_net'], places=2)
        long_run = self.run_calc(years=50, monthly=100)
        self.assertLessEqual(len(long_run["points"]), 175)
        self.assertEqual(50, long_run['yearly'][-1]['year'])

    def test_invalid_inputs_are_rejected(self):
        bad = ({'initial': -1}, {'initial': 0, 'monthly': 0}, {'years': 0, 'extra_months': 0}, {'years': 51}, {'rate': -1}, {'rate': 101},
               {'rate_kind': 'month', 'rate': 11}, {'rate_kind': 'cdi', 'rate': 301, 'cdi': 10}, {'tax': 'x'}, {'timing': 'x'}, {'rate_kind': 'x'},
               {'inflation': 101}, {'initial': 'abc'}, {'monthly': float('inf')}, {'contribution_growth': 101})
        for changes in bad:
            with self.assertRaises(ValueError, msg=str(changes)):
                self.run_calc(**changes)
        with self.assertRaises(ValueError):
            future.calculator([])
        def broken():
            raise OSError('sem rede')
        with self.assertRaisesRegex(ValueError, 'CDI'):
            future.calculator({'initial': 1000, 'years': 1, 'rate_kind': 'cdi', 'rate': 100}, cdi_fetcher=broken)


if __name__ == '__main__':
    unittest.main()
