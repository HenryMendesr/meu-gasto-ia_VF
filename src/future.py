"""Projeção dos próximos 12 meses: renda, gastos e rendimento da renda fixa.

A projeção parte do último ano fechado (os 12 meses antes do mês atual, que
ainda está aberto) e usa as mesmas definições do Início:

* gasto do mês = lançamentos em dinheiro (voucher fica de fora), pela data do
  caixa (pagamento real de dívidas e contas fixas já pagas);
* renda do mês = ``trust.income_basis`` (declarada, importada ou salário
  programado).

Cada gasto cai em um de quatro grupos, para nada ser contado duas vezes:

* ``fixed``: contas fixas cadastradas (futuro conhecido, não usa média);
* ``debts``: empréstimos e financiamentos (parcelas conhecidas, acabam sozinhas);
* ``installments``: cartão e compras parceladas (maior entre o já parcelado e a
  média do último ano);
* ``daily``: o resto (maior entre o já agendado e a média do último ano).

Tudo é estimativa a partir do passado: não é previsão nem promessa.
"""
from __future__ import annotations

import calendar
import math
import re
import unicodedata
from datetime import date
from decimal import Decimal

try:
    from src import cards, investments, recurring, trust, runtime_storage as storage
except ImportError:
    import cards, investments, recurring, trust
    import runtime_storage as storage

HORIZON = 12
WINDOW = 12
MODES = {'average', 'same_month'}
DEBT_KINDS = {'loan', 'debt', 'asset'}
KINDS = ('daily', 'installments', 'fixed', 'debts')
# Rendimentos de LCI, LCA e similares são isentos para pessoa física.
EXEMPT_NAME = re.compile(r'\b(lci|lca|lig|cri|cra)\b|incentivad')


# ---------------------------------------------------------------- calendário
def shift(month: str, offset: int) -> str:
    year, number = (int(part) for part in month.split('-'))
    total = year * 12 + number - 1 + offset
    return f'{total // 12:04d}-{total % 12 + 1:02d}'


def month_end(month: str) -> date:
    year, number = (int(part) for part in month.split('-'))
    return date(year, number, calendar.monthrange(year, number)[1])


def fold(text) -> str:
    plain = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode()
    return ' '.join(plain.lower().split())


# ----------------------------------------------------------------- gastos
def kind(row: dict):
    """Grupo do lançamento na projeção; ``None`` para voucher (fora do caixa)."""
    if row['payment'] == 'Voucher':
        return None
    finance = row.get('finance') or {}
    if finance.get('fixed_expense_id'):
        return 'fixed'
    if finance.get('financing_kind') in DEBT_KINDS:
        return 'debts'
    if (finance.get('card_purchase_id') or finance.get('invoice_key') or str(row.get('id', '')).startswith('refund:')
            or row.get('installment_group') or (row.get('installment_count') or 0) > 1):
        return 'installments'
    return 'daily'


def cash_day(row: dict) -> str:
    """Mesma regra de ``finance_rules.projected_expenses``: dívida ou conta fixa paga vale no dia do pagamento."""
    finance = row.get('finance') or {}
    if finance.get('paid') and (finance.get('financing_kind') in DEBT_KINDS or finance.get('fixed_expense_id')):
        return finance.get('paid_date') or row['date']
    return row['date']


def spending_by_month(rows: list[dict], skip_names: set[str] | None = None) -> dict[str, dict[str, Decimal]]:
    """Soma por mês e grupo. ``skip_names`` tira lançamentos avulsos que repetem uma conta fixa."""
    months: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        group = kind(row)
        if group is None:
            continue
        if group == 'daily' and skip_names and fold(row.get('where')) in skip_names:
            continue
        bucket = months.setdefault(cash_day(row)[:7], dict.fromkeys(KINDS, Decimal(0)))
        bucket[group] += Decimal(str(row['amount']))
    return months


def month_spending(rows: list[dict], month: str) -> float:
    """Total em dinheiro do mês, igual ao usado no Início (ver ``finance_rules.projected_expenses``)."""
    return float(sum(spending_by_month(rows).get(month, {}).values(), Decimal(0)))


# ------------------------------------------------------------ renda fixa
def pt(value: float) -> str:
    """Número para texto em português: 14,9 em vez de 14.9."""
    return f'{value:g}'.replace('.', ',')


def tax_rate(days: int) -> float:
    """IR regressivo da renda fixa pela idade da aplicação."""
    if days <= 180:
        return .225
    if days <= 360:
        return .20
    if days <= 720:
        return .175
    return .15


# IOF sobre o rendimento resgatado antes de 30 dias (percentual por dia de aplicação, 1 a 29).
IOF = [96, 93, 90, 86, 83, 80, 76, 73, 70, 66, 63, 60, 56, 53, 50, 46, 43, 40, 36, 33, 30, 26, 23, 20, 16, 13, 10, 6, 3]


def iof_rate(days: int) -> float:
    return IOF[days - 1] / 100 if 1 <= days <= len(IOF) else 0.0


def redemption_tax(gain: float, days: int) -> float:
    """IOF e IR cobrados sobre o rendimento se resgatar com ``days`` dias de aplicação."""
    gain = max(0.0, gain)
    iof = gain * iof_rate(days)
    return iof + (gain - iof) * tax_rate(days)


def rate_label(item: dict) -> str:
    rate = item.get('contracted_rate') or 0
    kind_name = item.get('profitability_type')
    if kind_name == 'CDI':
        return f'{pt(rate)}% do CDI'
    if kind_name == 'IPCA + taxa':
        return f'IPCA + {pt(rate)}% ao ano'
    return f"{pt(rate)}% ao {'mês' if item.get('rate_period') == 'month' else 'ano'}"


def fixed_income(store: dict, today: date, months: list[str]) -> dict:
    """Valor de cada renda fixa ao fim de cada mês, com a taxa que o app já guardou."""
    ends = [month_end(month) for month in months]
    monthly, monthly_net = [0.0] * len(months), [0.0] * len(months)
    items, skipped, cdi_rates, ipca_rates = [], [], set(), set()
    gross = net = tax_now = tax_end = 0.0
    for raw in store.get('investments', []):
        if raw.get('type') != 'Renda fixa':
            continue
        state = investments.calculated(raw)
        if state['current_value'] <= .004:
            continue
        name = raw.get('name') or 'Renda fixa'
        if investments.fixed_mode(raw) == 'manual':
            skipped.append({'name': name, 'reason': 'Saldo manual: o app não calcula rendimento para ele.'})
            continue
        if investments.fixed_annual_rate(raw) is None:
            index = 'CDI' if raw.get('profitability_type') == 'CDI' else 'IPCA'
            skipped.append({'name': name, 'reason': f'Sem {index} de referência: informe a taxa no investimento para projetar.'})
            continue
        if raw.get('profitability_type') == 'CDI':
            cdi_rates.add(raw['cdi_rate'])
        if raw.get('profitability_type') == 'IPCA + taxa':
            ipca_rates.add(raw['ipca_rate'])
        now = investments.fixed_state(raw, today)
        states = [investments.fixed_state(raw, end) for end in ends]
        end_state = states[-1]
        exempt = bool(EXEMPT_NAME.search(fold(name)))
        start = date.fromisoformat(raw['application_date'])
        maturity = raw.get('maturity_date')

        def owed(position: dict, day: date) -> float:
            # Os impostos incidem no resgate; depois do vencimento o prazo para de contar.
            if exempt:
                return 0.0
            if maturity:
                day = min(day, date.fromisoformat(maturity))
            return redemption_tax(position['value'] - position['principal'], max(0, (day - start).days))

        net_now = now['value'] - owed(now, today)
        previous_gross, previous_net = now['value'], net_now
        for index, (state, end) in enumerate(zip(states, ends)):
            net_value = state['value'] - owed(state, end)
            monthly[index] += state['value'] - previous_gross
            monthly_net[index] += net_value - previous_net
            previous_gross, previous_net = state['value'], net_value
        tax_now += owed(now, today)
        tax_end += owed(end_state, ends[-1])

        yield_gross = end_state['value'] - now['value']
        yield_net = (end_state['value'] - owed(end_state, ends[-1])) - net_now
        gross += yield_gross
        net += yield_net
        items.append({
            'id': raw['id'], 'name': name, 'institution': raw.get('institution', ''), 'rate': rate_label(raw),
            'value_now': round(now['value'], 2), 'value_end': round(end_state['value'], 2),
            'net_now': round(net_now, 2), 'net_end': round(end_state['value'] - owed(end_state, ends[-1]), 2),
            'yield_gross': round(yield_gross, 2), 'yield_net': round(yield_net, 2),
            'tax_note': 'isento (nome indica LCI, LCA ou incentivada)' if exempt else 'IR regressivo (15% a 22,5%) e IOF até 30 dias, descontados no resgate',
            'maturity_date': maturity,
            'matured': bool(maturity and maturity <= today.isoformat()),
            'matures_in_horizon': bool(maturity and today.isoformat() < maturity <= ends[-1].isoformat()),
        })
    return {'items': items, 'skipped': skipped, 'monthly': monthly, 'monthly_net': monthly_net, 'gross': gross, 'net': net,
            'tax_now': tax_now, 'tax_end': tax_end,
            'cdi_rates': sorted(cdi_rates), 'ipca_rates': sorted(ipca_rates)}


# ------------------------------------------------------ rendimento da sobra
def cdi_annual(cdi: float, percent: float) -> float:
    """Taxa anual de ``percent``% do CDI, pela mesma regra de ``investments.fixed_annual_rate``."""
    daily = math.expm1(math.log1p(cdi / 100) / 252)
    return math.expm1(252 * math.log1p(daily * percent / 100))


class Surplus:
    """A sobra de cada mês é aplicada no último dia do mês e rende juros compostos pelo calendário.

    Cada aplicação paga IOF e IR regressivo pela própria idade. Mês no vermelho resgata da carteira da
    sobra, na mesma proporção de todas as aplicações, até ela acabar."""

    def __init__(self, annual: float, today: date):
        self.annual, self.last, self.lots = annual, today, []

    def value(self, lot: list, day: date) -> float:
        return lot[0] * (1 + self.annual) ** (max(0, (day - lot[1]).days) / 365)

    def owed(self, lot: list, day: date) -> float:
        return redemption_tax(self.value(lot, day) - lot[0], max(0, (day - lot[1]).days))

    def accrue(self, day: date) -> tuple[float, float]:
        gross = net = 0.0
        for lot in self.lots:
            before, after = self.value(lot, self.last), self.value(lot, day)
            gross += after - before
            net += (after - self.owed(lot, day)) - (before - self.owed(lot, self.last))
        self.last = day
        return gross, net

    def apply(self, amount: float, day: date) -> None:
        if amount > 0:
            self.lots.append([amount, day])
        elif amount < 0 and self.lots:
            total = sum(self.value(lot, day) for lot in self.lots)
            scale = max(0.0, 1 - -amount / total) if total > 0 else 0.0
            for lot in self.lots:
                lot[0] *= scale

    def balance(self, day: date) -> float:
        return sum(self.value(lot, day) for lot in self.lots)


# --------------------------------------------------------------- projeção
def options(mode, salary_raise, inflation, raise_from, horizon: list[str], surplus_rate=100) -> dict:
    if mode not in MODES:
        raise ValueError('Escolha média do ano ou mês a mês')

    def percent(value, label, maximum=100):
        try:
            number = float(value or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{label} inválido') from exc
        if not math.isfinite(number) or not 0 <= number <= maximum:
            raise ValueError(f'{label} deve ficar entre 0% e {maximum}%')
        return number

    start = str(raise_from or horizon[0])
    if start not in horizon:
        raise ValueError('O mês do aumento precisa estar nos próximos 12 meses')
    return {'mode': mode, 'salary_raise': percent(salary_raise, 'Aumento do salário'),
            'inflation': percent(inflation, 'Reajuste dos gastos'), 'raise_from': start,
            'surplus_rate': percent(100 if surplus_rate is None else surplus_rate, 'Rendimento da sobra', 200)}


def project(user_id=None, mode='average', salary_raise=0, inflation=0, raise_from='', surplus_rate=100) -> dict:
    recurring.process_due(user_id)
    today = investments.investment_today()
    current = today.isoformat()[:7]
    horizon = [shift(current, step) for step in range(1, HORIZON + 1)]
    window = [shift(current, step) for step in range(-WINDOW, 0)]
    setting = options(mode, salary_raise, inflation, raise_from, horizon, surplus_rate)

    store = investments.load_store(user_id)
    prefs = store.get('preferences', {})
    rows = cards.planned_expenses(storage.read_expenses(user_id), prefs)
    incomes = storage.read_incomes(user_id)
    entries = storage.read_income_entries(user_id)

    # Contas fixas já cadastradas substituem lançamentos avulsos de mesmo nome.
    fixed_names = {fold(version['name']) for plan in prefs.get('fixed_expenses', []) for version in plan['versions']}
    history = spending_by_month(rows, fixed_names)
    known = spending_by_month(rows)
    skipped_amount = sum(float(known.get(month, {}).get('daily', 0) - history.get(month, {}).get('daily', 0)) for month in window)

    with_data = [month for month in window
                 if any(history.get(month, {}).get(group, 0) for group in ('daily', 'installments', 'debts'))]
    zero = dict.fromkeys(KINDS, Decimal(0))
    average = {group: float(sum((history.get(month, zero)[group] for month in with_data), Decimal(0))) / len(with_data)
               if with_data else 0.0 for group in ('daily', 'installments')}

    past_income = {month: float(trust.income_basis(month, incomes, entries, prefs)['expected']) for month in window}
    income_months = [month for month in window if past_income[month] > 0]
    income_average = sum(past_income[month] for month in income_months) / len(income_months) if income_months else 0.0

    result_months, fallback = [], 0
    wealth_state = fixed_income(store, today, horizon)
    summary_items = [investments.calculated(item) for item in store.get('investments', [])]
    held_variable = round(sum(item['current_value'] for item in summary_items if item['type'] != 'Renda fixa'), 2)
    fixed_now = round(sum(item['current_value'] for item in summary_items if item['type'] == 'Renda fixa'), 2)
    cash = round(store.get('cash_balance', 0), 2)
    # O patrimônio já desconta o que seria pago de IOF e IR se tudo fosse resgatado.
    wealth_start = round(fixed_now - wealth_state['tax_now'] + held_variable + cash, 2)
    cumulative_balance = cumulative_yield = cumulative_net = cumulative_fixed = cumulative_surplus = 0.0
    cdi_reference = min(wealth_state['cdi_rates']) if wealth_state['cdi_rates'] else None
    surplus_annual = cdi_annual(cdi_reference, setting['surplus_rate']) if cdi_reference is not None and setting['surplus_rate'] > 0 else None
    pool = Surplus(surplus_annual, today) if surplus_annual else None
    ends = [month_end(month) for month in horizon]
    totals = dict.fromkeys(KINDS, 0.0)
    income_total = 0.0

    for step, month in enumerate(horizon, start=1):
        base = shift(month, -WINDOW)
        by_month = setting['mode'] == 'same_month'
        same_spending = by_month and base in with_data
        same_income = by_month and past_income.get(base, 0) > 0
        if by_month and not same_spending:
            fallback += 1
        factor = (1 + setting['inflation'] / 100) ** (step / 12)
        planned = known.get(month, zero)
        values = {'fixed': float(planned['fixed']), 'debts': float(planned['debts'])}
        for group in ('daily', 'installments'):
            typical = float(history[base][group]) if same_spending else average[group]
            values[group] = max(float(planned[group]), typical * factor)
        values = {group: round(values[group], 2) for group in KINDS}
        spent = round(sum(values.values()), 2)

        salary = recurring.salary_basis(month, prefs)
        declared = float(incomes.get(month, {}).get('cash', 0) or 0)
        if salary['active'] and salary['expected'] > 0:
            income, source = float(salary['expected']), 'scheduled'
        elif declared > 0:
            income, source = declared, 'declared'
        elif same_income:
            income, source = past_income[base], 'same_month'
        elif income_average > 0:
            income, source = income_average, 'average'
        else:
            income, source = 0.0, 'none'
        if month >= setting['raise_from']:
            income *= 1 + setting['salary_raise'] / 100
        income = round(income, 2)

        balance = round(income - spent, 2)
        fixed_gain = round(wealth_state['monthly'][step - 1], 2)
        surplus_gain = surplus_net_gain = 0.0
        if pool:
            gross_part, net_part = pool.accrue(ends[step - 1])
            surplus_gain, surplus_net_gain = round(gross_part, 2), round(net_part, 2)
            pool.apply(balance, ends[step - 1])
        gained = round(fixed_gain + surplus_gain, 2)
        gained_net = round(wealth_state['monthly_net'][step - 1] + surplus_net_gain, 2)
        cumulative_balance = round(cumulative_balance + balance, 2)
        cumulative_fixed = round(cumulative_fixed + fixed_gain, 2)
        cumulative_surplus = round(cumulative_surplus + surplus_gain, 2)
        cumulative_yield = round(cumulative_fixed + cumulative_surplus, 2)
        cumulative_net = round(cumulative_net + gained_net, 2)
        income_total += income
        for group in KINDS:
            totals[group] += values[group]
        result_months.append({
            'month': month, 'income': income, 'income_source': source,
            'expenses': {**values, 'total': spent}, 'balance': balance, 'yield': gained, 'yield_net': gained_net, 'yield_fixed': fixed_gain, 'yield_surplus': surplus_gain,
            'surplus_balance': round(pool.balance(ends[step - 1]), 2) if pool else 0.0,
            'accumulated_balance': cumulative_balance,
            'wealth': round(wealth_start + cumulative_balance + cumulative_net, 2),
        })
    expenses_total = round(sum(totals.values()), 2)
    income_total = round(income_total, 2)

    last_year = {'income': round(sum(past_income[m] for m in income_months), 2), 'income_months': len(income_months),
                 'expenses': round(float(sum((sum(known.get(m, zero).values(), Decimal(0)) for m in with_data), Decimal(0))), 2),
                 'expense_months': len(with_data)}

    warnings = []
    if not with_data:
        warnings.append({'code': 'no_history', 'text': 'Ainda não há lançamentos nos últimos 12 meses fechados. A projeção mostra só o que já está cadastrado (contas fixas, parcelas e rendimentos).'})
    elif len(with_data) < 3:
        warnings.append({'code': 'very_short_history', 'text': f'Só {len(with_data)} dos últimos 12 meses têm lançamentos. A média ainda diz pouco sobre o ano inteiro.'})
    elif len(with_data) < WINDOW:
        warnings.append({'code': 'short_history', 'text': f'A média usa {len(with_data)} meses com lançamentos, não os 12 completos.'})
    if not income_months:
        warnings.append({'code': 'no_income', 'text': 'Nenhuma renda registrada nos últimos 12 meses. Cadastre salário em Ganhos e fixos para ver o resultado do ano.'})
    elif len(income_months) < len(with_data):
        warnings.append({'code': 'partial_income', 'text': f'Há renda registrada em {len(income_months)} meses, e a média usa só eles.'})
    if skipped_amount > 0:
        warnings.append({'code': 'fixed_duplicates', 'text': 'Lançamentos avulsos com o mesmo nome de uma conta fixa ficam fora da média, porque a conta fixa já entra na projeção.'})
    if fallback:
        warnings.append({'code': 'same_month_fallback', 'text': f'Em {fallback} {"mês" if fallback == 1 else "meses"} faltou o mesmo mês do ano passado; usei a média.'})
    deficits = [item['month'] for item in result_months if item['balance'] < 0]
    if deficits:
        warnings.append({'code': 'deficit', 'text': f'Em {len(deficits)} {"mês" if len(deficits) == 1 else "meses"} os gastos projetados passam da renda.', 'months': deficits})
    if wealth_state['cdi_rates']:
        rates = ' e '.join(f'{pt(rate)}%' for rate in wealth_state['cdi_rates'])
        warnings.append({'code': 'cdi_constant', 'text': f'O CDI fica em {rates} ao ano o tempo todo (a taxa salva em cada investimento). O CDI real muda; é uma projeção com base no último ano.'})
    if wealth_state['ipca_rates']:
        rates = ' e '.join(f'{pt(rate)}%' for rate in wealth_state['ipca_rates'])
        warnings.append({'code': 'ipca_constant', 'text': f'O IPCA fica em {rates} ao ano, como salvo no investimento.'})
    if pool and cumulative_surplus:
        percent_text = pt(setting['surplus_rate'])
        annual_text = f'{surplus_annual * 100:.2f}'.replace('.', ',')
        warnings.append({'code': 'surplus_yield', 'text': f'A sobra de cada mês é aplicada no fim do mês e rende {percent_text}% do CDI ({annual_text}% ao ano), com IR e IOF no resgate. Mude ou desligue em Ajustes.'})
    elif setting['surplus_rate'] > 0 and cdi_reference is None and any(item['balance'] > 0 for item in result_months):
        warnings.append({'code': 'surplus_no_cdi', 'text': 'A sobra fica parada: nenhuma renda fixa tem CDI de referência para calcular o rendimento dela.'})
    if held_variable > 0:
        warnings.append({'code': 'variable_flat', 'text': 'Ações, fundos imobiliários, ETFs e criptomoedas ficam no valor atual, sem projetar preço.'})

    return {
        'status': 'ok', 'today': today.isoformat(), 'settings': setting,
        'basis': {'from': window[0], 'to': window[-1], 'months_with_expenses': len(with_data), 'months_with_income': len(income_months),
                  'daily_average': round(average['daily'], 2), 'installments_average': round(average['installments'], 2),
                  'income_average': round(income_average, 2)},
        'months': result_months,
        'totals': {'income': income_total, 'expenses': {**{group: round(totals[group], 2) for group in KINDS}, 'total': expenses_total},
                   'balance': round(income_total - expenses_total, 2), 'yield_gross': cumulative_yield,
                   'yield_fixed': cumulative_fixed, 'yield_surplus': cumulative_surplus,
                   'yield_net': cumulative_net, 'tax_on_yield': round(cumulative_yield - cumulative_net, 2),
                   'tax_now': round(wealth_state['tax_now'], 2),
                   'surplus_end': result_months[-1]['surplus_balance'], 'wealth_start': wealth_start,
                   'wealth_end': result_months[-1]['wealth'], 'held_variable': held_variable},
        'monthly_average': {'income': round(income_total / HORIZON, 2), 'expenses': round(expenses_total / HORIZON, 2),
                            'balance': round((income_total - expenses_total) / HORIZON, 2)},
        'last_year': last_year,
        'investments': wealth_state['items'], 'skipped_investments': wealth_state['skipped'],
        'warnings': warnings,
    }


# ------------------------------------------- quanto uma aplicação rende daqui a N anos
OUTLOOK_YEARS = (1, 3, 5, 10)


def add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:                       # 29 de fevereiro
        return day.replace(year=day.year + years, day=28)


def outlook_years(years) -> list[int]:
    if years in (None, '', []):
        return list(OUTLOOK_YEARS)
    if not isinstance(years, (list, tuple)):
        raise ValueError('Prazos inválidos')
    try:
        values = sorted({int(year) for year in years})
    except (TypeError, ValueError) as exc:
        raise ValueError('Prazos inválidos') from exc
    if not values or len(values) > 8 or values[0] < 1 or values[-1] > 50:
        raise ValueError('Escolha até 8 prazos, de 1 a 50 anos')
    return values


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, month_end(f'{year:04d}-{month:02d}').day))


def outlook_item(item: dict, horizons: list[int], cdi_source: str | None = None, curve_years: int | None = None) -> dict | None:
    """Projeção de uma renda fixa já normalizada, levando em conta resgates parciais já feitos."""
    today = investments.investment_today()
    now = investments.fixed_state(item, today)
    if now['value'] <= .004:
        return None
    annual = investments.fixed_annual_rate(item)
    start = date.fromisoformat(item['application_date'])
    maturity = date.fromisoformat(item['maturity_date']) if item.get('maturity_date') else None
    principal = now['principal']
    exempt = bool(EXEMPT_NAME.search(fold(item['name'])))

    def priced(day: date) -> tuple[float, float]:
        stop = min(day, maturity) if maturity else day
        gross = investments.fixed_state(item, day)['value']
        return gross, 0.0 if exempt else redemption_tax(gross - principal, max(0, (stop - start).days))

    def row(day: date, **extra) -> dict:
        gross, tax = priced(day)
        return {'date': day.isoformat(), 'gross': round(gross, 2), 'gain_gross': round(gross - principal, 2),
                'tax': round(tax, 2), 'net': round(gross - tax, 2), 'gain_net': round(gross - tax - principal, 2),
                'matured': bool(maturity and day > maturity), **extra}

    base = max(today, start)
    rows = [row(add_years(base, count), years=count) for count in horizons]
    curve = []
    if curve_years:
        months = curve_years * 12
        step = max(1, math.ceil(months / 60))
        days = [add_months(base, number) for number in range(0, months, step)] + [add_years(base, curve_years)]
        for day in days:
            gross, tax = priced(day)
            curve.append({'date': day.isoformat(), 'gross': round(gross, 2), 'net': round(gross - tax, 2)})
    notes = []
    if item['profitability_type'] == 'CDI':
        notes.append(f"O CDI fica em {pt(item['cdi_rate'])}% ao ano até o fim do prazo. O CDI real muda, então é uma estimativa.")
    elif item['profitability_type'] == 'IPCA + taxa':
        notes.append(f"O IPCA fica em {pt(item['ipca_rate'])}% ao ano até o fim do prazo.")
    if any(item_row['matured'] for item_row in rows):
        notes.append('Depois do vencimento o valor não rende mais: não considero reinvestimento.')
    return {
        'principal': principal, 'annual_rate': round(annual * 100, 4), 'monthly_rate': round(math.expm1(math.log1p(annual) / 12) * 100, 4),
        'cdi_rate': item.get('cdi_rate'), 'cdi_source': cdi_source, 'exempt': exempt,
        'tax_note': 'isento (nome indica LCI, LCA ou incentivada)' if exempt else 'IR regressivo (22,5% a 15%) e IOF até 30 dias, como se resgatasse na data',
        'today': row(today) if today >= start else None,
        'maturity': row(maturity, years=None) if maturity and maturity > today else None,
        'rows': rows, 'curve': curve, 'notes': notes,
    }


def outlook(payload: dict, years=None, cdi_fetcher=None) -> dict:
    """Projeção de uma aplicação de renda fixa (ainda sem salvar) com a taxa atual mantida até o prazo.

    Os valores saem brutos e líquidos de IOF e IR, como se o resgate fosse feito na data.
    Sem CDI informado, usa o CDI de hoje do Banco Central."""
    if not isinstance(payload, dict):
        raise ValueError('Dados do investimento inválidos')
    horizons = outlook_years(years if years is not None else payload.get('outlook_years'))
    data = {key: value for key, value in payload.items() if key != 'outlook_years'}
    data['type'] = 'Renda fixa'
    cdi_source = None
    if data.get('profitability_type') == 'CDI' and data.get('cdi_rate') in (None, ''):
        data['cdi_rate'], cdi_source = current_cdi(cdi_fetcher)
    item = investments.normalize_payload(data)
    if investments.fixed_mode(item) == 'manual':
        raise ValueError('Saldo manual não rende sozinho. Escolha atualização automática para projetar.')
    if investments.fixed_annual_rate(item) is None:
        raise ValueError('Informe o CDI de referência.' if item['profitability_type'] == 'CDI' else 'Informe o IPCA de referência.')
    return outlook_item(item, horizons, cdi_source)


def current_cdi(cdi_fetcher=None) -> tuple[float, str]:
    try:
        fetched = (cdi_fetcher or investments.fetch_cdi_rate)()
        return fetched['rate'], fetched['source']
    except Exception as exc:                 # rede, resposta fora do padrão, etc.
        raise ValueError('Não consegui buscar o CDI de hoje. Informe o CDI anual de referência.') from exc


def portfolio_outlook(user_id=None, years=None, cdi_fetcher=None) -> dict:
    """Projeção de todas as rendas fixas já cadastradas, item a item e somadas por prazo."""
    horizons = outlook_years(years)
    store = investments.load_store(user_id)
    items, skipped, fetched = [], [], None
    for raw in store.get('investments', []):
        if raw.get('type') != 'Renda fixa':
            continue
        name = raw.get('name') or 'Renda fixa'
        if investments.calculated(raw)['current_value'] <= .004:
            continue
        if investments.fixed_mode(raw) == 'manual':
            skipped.append({'id': raw['id'], 'name': name, 'reason': 'Saldo manual: o app não calcula rendimento para ele.'})
            continue
        data, source = dict(raw), None
        if raw.get('profitability_type') == 'CDI' and raw.get('cdi_rate') is None:
            try:
                if fetched is None:
                    fetched = current_cdi(cdi_fetcher)
                data['cdi_rate'], source = fetched
            except ValueError as exc:
                skipped.append({'id': raw['id'], 'name': name, 'reason': str(exc)})
                continue
        if investments.fixed_annual_rate(data) is None:
            skipped.append({'id': raw['id'], 'name': name, 'reason': 'Sem IPCA de referência: informe a taxa no investimento para projetar.'})
            continue
        result = outlook_item(data, horizons, source, max(horizons))
        if result:
            items.append({'id': raw['id'], 'name': name, 'institution': raw.get('institution', ''), 'rate': rate_label(raw), **result})
    totals = []
    for index, count in enumerate(horizons):
        rows = [item['rows'][index] for item in items]
        gross, tax, net = (round(sum(row[key] for row in rows), 2) for key in ('gross', 'tax', 'net'))
        principal = sum(item['principal'] for item in items)
        totals.append({'years': count, 'gross': gross, 'tax': tax, 'net': net, 'gain_net': round(net - principal, 2)})
    return {'years': horizons, 'items': items, 'skipped': skipped, 'totals': totals,
            'principal': round(sum(item['principal'] for item in items), 2),
            'notes': [note for note in dict.fromkeys(note for item in items for note in item['notes'])]}


# ------------------------------------------------------- calculadora de juros compostos
TAX_MODES = {'regressive', 'exempt'}
RATE_KINDS = {'year', 'month', 'cdi'}


def calculator(payload: dict, cdi_fetcher=None) -> dict:
    """Simula valor inicial + aportes mensais com juros compostos, bruto e líquido de IR.

    Juros mensais equivalentes à taxa anual, aportes no fim (ou no início) de cada mês e,
    se escolhido, aporte reajustado uma vez por ano. O IR regressivo conta a idade de cada aporte."""
    if not isinstance(payload, dict):
        raise ValueError('Dados da simulação inválidos')

    def number(key, label, minimum=0.0, maximum=None, default=0.0):
        value = payload.get(key)
        try:
            result = float(default if value in (None, '') else value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{label} inválido') from exc
        if not math.isfinite(result) or result < minimum or (maximum is not None and result > maximum):
            limit = f' entre {minimum:g} e {maximum:g}' if maximum is not None else f' a partir de {minimum:g}'
            raise ValueError(f'{label} deve ficar{limit}')
        return result

    initial = number('initial', 'Valor inicial', 0, 100_000_000)
    monthly = number('monthly', 'Aporte mensal', 0, 10_000_000)
    if initial + monthly <= 0:
        raise ValueError('Informe um valor inicial ou um aporte mensal')
    growth = number('contribution_growth', 'Reajuste do aporte', 0, 100)
    inflation = number('inflation', 'Inflação', 0, 100)
    years = int(number('years', 'Anos', 0, 50))
    extra = int(number('extra_months', 'Meses', 0, 11))
    months = years * 12 + extra
    if not 1 <= months <= 600:
        raise ValueError('Escolha um prazo de 1 mês a 50 anos')
    kind = str(payload.get('rate_kind') or 'year')
    tax_mode = str(payload.get('tax') or 'regressive')
    timing = str(payload.get('timing') or 'end')
    if kind not in RATE_KINDS or tax_mode not in TAX_MODES or timing not in {'end', 'start'}:
        raise ValueError('Opção inválida na simulação')

    cdi = cdi_source = None
    if kind == 'cdi':
        rate = number('rate', 'Percentual do CDI', 0, 300, 100)
        cdi_value = payload.get('cdi')
        if cdi_value in (None, ''):
            cdi, cdi_source = current_cdi(cdi_fetcher)
        else:
            cdi = number('cdi', 'CDI anual', 0, 100)
        annual = cdi_annual(cdi, rate)
    elif kind == 'month':
        rate = number('rate', 'Taxa ao mês', 0, 10)
        annual = (1 + rate / 100) ** 12 - 1
    else:
        rate = number('rate', 'Taxa ao ano', 0, 100)
        annual = rate / 100
    step = (1 + annual) ** (1 / 12)

    # (valor aplicado, mês em que entra). 'end' entra no fim do mês m; 'start', no começo.
    lots = [[initial, 0]] if initial else []
    for month in range(1, months + 1):
        amount = monthly * (1 + growth / 100) ** ((month - 1) // 12)
        if amount:
            lots.append([amount, month if timing == 'end' else month - 1])
    exempt = tax_mode == 'exempt'

    def at(month: int) -> dict:
        entered = [lot for lot in lots if lot[1] <= month]
        invested = sum(lot[0] for lot in entered)
        gross = sum(lot[0] * step ** (month - lot[1]) for lot in entered)
        tax = 0.0 if exempt else sum(
            max(0.0, lot[0] * step ** (month - lot[1]) - lot[0]) * tax_rate(round((month - lot[1]) * 365 / 12))
            for lot in entered)
        return {'month': month, 'invested': round(invested, 2), 'gross': round(gross, 2), 'tax': round(tax, 2),
                'net': round(gross - tax, 2), 'gain_net': round(gross - tax - invested, 2)}

    chart_step = max(1, math.ceil(months / 120))
    sample = sorted({0, months, *range(chart_step, months, chart_step), *range(12, months, 12)})
    points = {month: at(month) for month in sample}
    last = points[months]
    yearly = [{'year': month // 12, **points[month]} for month in sorted(points) if month % 12 == 0 and month]
    if months % 12:
        yearly.append({'year': months / 12, **last})
    final_contribution = monthly * (1 + growth / 100) ** ((months - 1) // 12)
    real = last['net'] / (1 + inflation / 100) ** (months / 12) if inflation else None
    notes = []
    if kind == 'cdi':
        notes.append(f'O CDI fica em {pt(cdi)}% ao ano durante todo o prazo. O CDI real muda, então é uma estimativa.')
    if exempt:
        notes.append('Sem imposto: vale para LCI, LCA, poupança e outras aplicações isentas.')
    else:
        notes.append('IR regressivo da renda fixa (22,5% a 15%) pela idade de cada aporte, descontado no resgate. IOF só vale nos primeiros 30 dias e não entra.')
    if inflation:
        notes.append('Valor de hoje: o líquido final dividido pela inflação acumulada do prazo.')
    return {
        'summary': {**last, 'gain_gross': round(last['gross'] - last['invested'], 2), 'annual_rate': round(annual * 100, 4),
                    'monthly_rate': round((step - 1) * 100, 4), 'months': months, 'final_contribution': round(final_contribution, 2),
                    'real_net': round(real, 2) if real is not None else None},
        'yearly': yearly, 'points': [points[month] for month in sorted(points)],
        'cdi_rate': cdi, 'cdi_source': cdi_source, 'notes': notes,
    }
