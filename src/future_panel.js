// Futuro: projeção dos próximos 12 meses. O cálculo é feito no servidor (/api/future);
// aqui só ficam os ajustes, os gráficos e os textos.
const FU_STORAGE='futuro.ajustes.v1';
const FU_DEFAULTS={mode:'average',raise:'',raiseFrom:'',inflation:'',surplus:'100'};
const fuState={settings:{...FU_DEFAULTS},data:null,stale:true,seq:0,controller:null,timer:0};
const fuPanel=document.querySelector('#futurePanel');
const fuEl=id=>document.getElementById(id);
const fuCompact=new Intl.NumberFormat('pt-BR',{notation:'compact',maximumFractionDigits:0});
const fuCompactBrl=new Intl.NumberFormat('pt-BR',{style:'currency',currency:'BRL',notation:'compact',maximumFractionDigits:1});
const fuBrl=value=>brl(Math.abs(value)<.005?0:value);
const fuSigned=value=>(value>=.005?'+\u00a0':'')+fuBrl(value);
const fuMonthDate=key=>{const [year,month]=key.split('-').map(Number);return new Date(year,month-1,1)};
const fuMonthName=key=>fuMonthDate(key).toLocaleDateString('pt-BR',{month:'short'}).replace('.','');
const fuMonthShort=key=>`${fuMonthName(key)}/${key.slice(2,4)}`;
const fuMonthLong=key=>fuMonthDate(key).toLocaleDateString('pt-BR',{month:'long',year:'numeric'});
const fuDay=iso=>iso?iso.split('-').reverse().join('/'):'';
const fuPlural=(count,one,many)=>`${count} ${count===1?one:many}`;

function fuLoadSettings(){
  try{
    const saved=JSON.parse(localStorage.getItem(FU_STORAGE)||'null');
    if(saved&&typeof saved==='object')fuState.settings={mode:saved.mode==='same_month'?'same_month':'average',raise:String(saved.raise??''),raiseFrom:String(saved.raiseFrom??''),inflation:String(saved.inflation??''),surplus:String(saved.surplus??'100')};
  }catch(error){}
}
function fuSaveSettings(){try{localStorage.setItem(FU_STORAGE,JSON.stringify(fuState.settings))}catch(error){}}
function fuPercent(text,label,maximum=100,empty=0){
  const raw=String(text??'').trim().replace('%','').replace(',','.');
  if(!raw)return {value:empty};
  const value=Number(raw);
  if(!Number.isFinite(value)||value<0||value>maximum)return {error:`${label}: informe um número entre 0 e ${maximum}.`};
  return {value};
}
function fuFormError(message,retry){
  const box=fuEl('fuFormError');
  box.hidden=!message;
  box.replaceChildren();
  if(!message)return;
  box.append(message);
  if(retry){const button=document.createElement('button');button.type='button';button.className='ov-link';button.dataset.fuRetry='1';button.textContent=' Tentar de novo';box.append(button)}
}
function fuSyncControls(){
  const {mode,raise,raiseFrom,inflation,surplus}=fuState.settings;
  document.querySelectorAll('[data-fu-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.fuMode===mode)));
  fuEl('fuModeHint').textContent=mode==='same_month'?'Cada mês repete o mesmo mês dos últimos 12 meses (julho de 2027 usa julho de 2026).':'Cada mês recebe a média mensal dos últimos 12 meses fechados.';
  if(document.activeElement!==fuEl('fuRaise'))fuEl('fuRaise').value=raise;
  if(document.activeElement!==fuEl('fuInflation'))fuEl('fuInflation').value=inflation;
  if(document.activeElement!==fuEl('fuSurplus'))fuEl('fuSurplus').value=surplus;
  const select=fuEl('fuRaiseFrom');
  if(raiseFrom&&[...select.options].some(option=>option.value===raiseFrom))select.value=raiseFrom;
}
function fuFillMonths(months,selected){
  const select=fuEl('fuRaiseFrom');
  select.replaceChildren(...months.map(item=>{const option=document.createElement('option');option.value=item.month;option.textContent=fuMonthLong(item.month);return option}));
  select.value=months.some(item=>item.month===selected)?selected:months[0].month;
  select.disabled=false;
}
function fuQuery(){
  const {mode,raise,raiseFrom,inflation,surplus}=fuState.settings;
  const salary=fuPercent(raise,'Aumento de salário'),prices=fuPercent(inflation,'Reajuste dos gastos'),idle=fuPercent(surplus,'Rendimento da sobra',200,100);
  if(salary.error||prices.error||idle.error)return {error:salary.error||prices.error||idle.error};
  const params=new URLSearchParams({mode,salary_raise:String(salary.value),inflation:String(prices.value),surplus_rate:String(idle.value)});
  const horizon=fuState.data?.months.some(item=>item.month===raiseFrom);
  if(salary.value>0&&raiseFrom&&horizon)params.set('salary_raise_from',raiseFrom);
  return {params};
}

async function loadFuture(){
  const query=fuQuery();
  if(query.error){fuFormError(query.error);return}
  fuFormError('');
  const seq=++fuState.seq;
  fuState.controller?.abort();
  const controller=fuState.controller=new AbortController();
  fuEl('fuResults').setAttribute('aria-busy','true');
  try{
    const response=await fetch('/api/future?'+query.params,{cache:'no-store',signal:controller.signal});
    if(response.status===401){location.href='/login';return}
    const body=await response.json().catch(()=>({}));
    if(seq!==fuState.seq)return;
    if(!response.ok||!body.ok)throw Error(body.error||'Não foi possível calcular a projeção.');
    fuState.data=body;fuState.stale=false;
    fuRender(body);
    fuEl('fuResults').setAttribute('aria-busy','false');
  }catch(error){
    if(error.name==='AbortError'||seq!==fuState.seq)return;
    fuEl('fuResults').setAttribute('aria-busy','false');
    fuFormError(error.message||'Não foi possível calcular a projeção.',true);
  }
}
function fuSchedule(delay=350){clearTimeout(fuState.timer);fuState.timer=setTimeout(loadFuture,delay)}
function fuVisible(){return !fuPanel.hidden}

function fuNiceTicks(max){
  const rough=max/4,power=10**Math.floor(Math.log10(rough||1)),step=[1,2,2.5,5,10].map(m=>m*power).find(v=>v>=rough)||power;
  const top=Math.ceil(max/step)*step;
  return {top:top||1,ticks:Array.from({length:Math.round(top/step)+1},(_,i)=>i*step)};
}
function fuRenderBars(months){
  const W=640,H=250,left=54,right=8,top=14,bottom=30,width=W-left-right,height=H-top-bottom;
  const max=Math.max(1,...months.flatMap(item=>[item.income,item.expenses.total]));
  const {top:ceiling,ticks}=fuNiceTicks(max),y=value=>top+height-value/ceiling*height;
  const group=width/months.length,bar=Math.min(18,group*.34);
  const grid=ticks.map(value=>`<line class="fu-grid" x1="${left}" x2="${W-right}" y1="${y(value)}" y2="${y(value)}"/><text class="ov-axis" x="${left-6}" y="${y(value)+4}" text-anchor="end">${fuCompact.format(value)}</text>`).join('');
  const groups=months.map((item,index)=>{
    const x=left+group*index+group/2,balance=item.balance;
    const label=`${fuMonthLong(item.month)}: renda ${fuBrl(item.income)}, gastos ${fuBrl(item.expenses.total)}, sobra ${fuBrl(balance)}`;
    return `<g><title>${esc(label)}</title><rect class="ov-bar-in" x="${x-bar-1}" y="${y(item.income)}" width="${bar}" height="${Math.max(0,top+height-y(item.income))}" rx="3"/><rect class="ov-bar-out" x="${x+1}" y="${y(item.expenses.total)}" width="${bar}" height="${Math.max(0,top+height-y(item.expenses.total))}" rx="3"/><text class="ov-axis" x="${x}" y="${H-9}" text-anchor="middle">${esc(fuMonthName(item.month))}</text></g>`}).join('');
  fuEl('fuBars').innerHTML=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Renda e gastos projetados por mês">${grid}<line class="ov-base" x1="${left}" x2="${W-right}" y1="${top+height}" y2="${top+height}"/>${groups}</svg>`;
}
function fuRenderWealth(data){
  const W=640,H=250,left=54,right=18,top=26,bottom=30,width=W-left-right,height=H-top-bottom;
  const points=[{label:'hoje',value:data.totals.wealth_start},...data.months.map(item=>({label:fuMonthName(item.month),value:item.wealth,month:item.month}))];
  const low=Math.min(...points.map(point=>point.value)),high=Math.max(...points.map(point=>point.value)),span=Math.max(high-low,Math.abs(high)*.02,1);
  const floor=low>=0?Math.max(0,low-span*.25):low-span*.25,ceiling=high+span*.25;
  const x=index=>left+width*index/(points.length-1),y=value=>top+height-(value-floor)/(ceiling-floor)*height;
  const ticks=[0,1,2,3].map(step=>floor+(ceiling-floor)*step/3);
  const grid=ticks.map(value=>`<line class="fu-grid" x1="${left}" x2="${W-right}" y1="${y(value)}" y2="${y(value)}"/><text class="ov-axis" x="${left-6}" y="${y(value)+4}" text-anchor="end">${fuCompact.format(value)}</text>`).join('');
  const path=points.map((point,index)=>`${index?'L':'M'}${x(index).toFixed(1)} ${y(point.value).toFixed(1)}`).join(' ');
  const area=`${path} L${x(points.length-1).toFixed(1)} ${top+height} L${x(0).toFixed(1)} ${top+height} Z`;
  const labels=points.map((point,index)=>index===0||index%3===0?`<text class="ov-axis" x="${x(index)}" y="${H-9}" text-anchor="${index===0?'start':index===points.length-1?'end':'middle'}">${esc(point.label)}</text>`:'').join('');
  const last=points.length-1;
  fuEl('fuWealth').innerHTML=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Patrimônio projetado: de ${esc(fuBrl(points[0].value))} para ${esc(fuBrl(points[last].value))}">${grid}<path class="fu-line-area" d="${area}"/><path class="ov-line" d="${path}"/><circle class="ov-dot" cx="${x(0)}" cy="${y(points[0].value)}" r="5"/><circle class="ov-dot" cx="${x(last)}" cy="${y(points[last].value)}" r="5"/><text class="ov-dot-label" x="${x(0)+4}" y="${y(points[0].value)+24}" text-anchor="start">${esc(fuCompactBrl.format(points[0].value))}</text><text class="ov-dot-label" x="${x(last)}" y="${y(points[last].value)-12}" text-anchor="end">${esc(fuCompactBrl.format(points[last].value))}</text>${labels}</svg>`;
}

const FU_SPEND=[
  {key:'fixed',label:'Contas fixas',color:'var(--red)',note:'Cadastradas em Ganhos e fixos'},
  {key:'daily',label:'Dia a dia',color:'var(--amber)',note:'Mercado, lazer, transporte e outros gastos avulsos'},
  {key:'installments',label:'Parcelas no cartão',color:'var(--blue)',note:'Parcelas já assumidas; se o histórico for maior, vale o histórico'},
  {key:'debts',label:'Dívidas e financiamentos',color:'#a98bff',note:'Parcelas do calendário de Dívidas'}
];
const FU_INCOME_SOURCE={scheduled:'salário programado',declared:'renda informada',same_month:'mesmo mês do ano passado',average:'média do ano',none:'sem renda'};

function fuRenderSummary(data){
  const {totals,months,monthly_average:average,last_year:last,settings,basis}=data;
  const first=months[0].month,end=months[months.length-1].month;
  const hasIncome=totals.income>0,deficit=totals.balance<0;
  const status=fuEl('fuStatus');
  status.textContent=`${fuMonthShort(first)} a ${fuMonthShort(end)}`;
  status.className='ov-status '+(deficit?'is-bad':'is-good');
  const how=settings.mode==='same_month'?'repete cada mês do ano passado':'usa a média mensal';
  fuEl('fuBasis').textContent=`Base: ${fuMonthLong(basis.from)} a ${fuMonthLong(basis.to)}, os 12 últimos meses fechados. A projeção ${how}: gastos do dia a dia de ${fuBrl(basis.daily_average)} por mês, ${basis.income_average>0?`renda média de ${fuBrl(basis.income_average)} por mês`:'sem renda registrada'}.`;
  const balance=fuEl('fuBalance');
  balance.textContent=fuSigned(totals.balance);
  balance.className='ov-big '+(deficit?'is-bad':'is-good');
  const chip=fuEl('fuAvg');chip.textContent=`${fuSigned(average.balance)} por mês`;
  const spent=totals.expenses.total;
  const usedShare=hasIncome?Math.min(1,spent/totals.income):0;
  fuEl('fuUse').innerHTML=hasIncome?`<i class="s-paid" style="width:${(usedShare*100).toFixed(1)}%"></i>${usedShare<1?`<i class="s-free" style="width:${((1-usedShare)*100).toFixed(1)}%"></i>`:''}`:'';
  fuEl('fuUseLegend').innerHTML=hasIncome?`<span><i class="s-paid"></i>Gastos: ${Math.round(spent/totals.income*100)}% da renda</span>${deficit?'':`<span><i class="s-free"></i>Sobra: ${Math.round(totals.balance/totals.income*100)}%</span>`}`:'<span>Sem renda registrada para comparar.</span>';
  fuEl('fuIncome').textContent=fuBrl(totals.income);
  const sources={};months.forEach(item=>{sources[item.income_source]=(sources[item.income_source]||0)+1});
  const parts=Object.entries(sources).sort((a,b)=>b[1]-a[1]).map(([key,count])=>`${FU_INCOME_SOURCE[key]||key}${Object.keys(sources).length>1?` (${count})`:''}`);
  const raise=Number(settings.salary_raise)>0?` · +${String(settings.salary_raise).replace('.',',')}% desde ${fuMonthShort(settings.raise_from)}`:'';
  fuEl('fuIncomeNote').textContent=(parts.join(', ')||'—')+raise;
  fuEl('fuExpenses').textContent=fuBrl(spent);
  const pastText=last.expense_months?` · últimos 12 meses: ${fuBrl(last.expenses)}${last.expense_months<12?` (${fuPlural(last.expense_months,'mês','meses')})`:''}`:'';
  fuEl('fuExpensesNote').textContent=`${fuBrl(average.expenses)} por mês${pastText}`;
  fuEl('fuYield').textContent=fuSigned(totals.yield_net);
  fuEl('fuYield').title=`Renda fixa ${fuBrl(totals.yield_fixed)} + sobra aplicada ${fuBrl(totals.yield_surplus)} (valores brutos)`;
  fuEl('fuYieldNote').textContent=totals.yield_gross>0?`Bruto ${fuBrl(totals.yield_gross)} menos ${fuBrl(totals.tax_on_yield)} de IR e IOF no resgate`:'Nenhuma renda fixa com taxa para projetar';
  const wealthDelta=totals.wealth_end-totals.wealth_start;
  const pill=fuEl('fuWealthNote');pill.textContent=`${fuSigned(wealthDelta)} no ano`;pill.title='Valor que sobraria se você resgatasse tudo, já descontados IR e IOF';pill.className='ov-pill '+(wealthDelta>=0?'is-good':'is-bad');
}
function fuRenderSpend(data){
  const {expenses}=data.totals,total=expenses.total;
  fuEl('fuSpendTotal').textContent=fuBrl(total);
  const rows=FU_SPEND.filter(item=>expenses[item.key]>0.004);
  fuEl('fuSpend').innerHTML=rows.length?rows.map(item=>{
    const value=expenses[item.key],share=total?value/total*100:0;
    return `<div class="fu-spend-row"><div class="fu-spend-top"><span>${esc(item.label)}</span><b>${esc(fuBrl(value))}</b></div><div class="ov-track" role="img" aria-label="${esc(item.label)}: ${Math.round(share)}% dos gastos"><i style="width:${share.toFixed(1)}%;--c:${item.color}"></i></div><small>${Math.round(share)}% · ${esc(fuBrl(value/12))} por mês · ${esc(item.note)}</small></div>`}).join(''):'<p class="ov-empty">Sem gastos projetados. Registre lançamentos ou contas fixas para ver o ano.</p>';
}
function fuRenderInvest(data){
  const end=fuMonthShort(data.months[data.months.length-1].month);
  const items=data.investments.map(item=>{
    const tag=item.matured?'<span class="fu-tag">já venceu</span>':item.matures_in_horizon?`<span class="fu-tag">vence em ${esc(fuDay(item.maturity_date))}</span>`:'';
    return `<article class="fu-inv"><div class="fu-inv-top"><strong>${esc(item.name)}${tag}</strong><span>${esc([item.institution,item.rate].filter(Boolean).join(' · '))}</span></div><dl><div><dt>Hoje</dt><dd>${esc(fuBrl(item.value_now))}</dd></div><div><dt>Em ${esc(end)}</dt><dd>${esc(fuBrl(item.value_end))}</dd></div><div><dt>Rende (bruto)</dt><dd class="is-good">${esc(fuSigned(item.yield_gross))}</dd></div><div><dt>Rende (líquido)</dt><dd>${esc(fuSigned(item.yield_net))}</dd></div></dl><small>Resgatando em ${esc(end)}: ${esc(fuBrl(item.net_end))} depois dos impostos. ${esc(item.tax_note||'')}</small></article>`}).join('');
  const skipped=data.skipped_investments.map(item=>`<article class="fu-inv is-skipped"><div class="fu-inv-top"><strong>${esc(item.name)}<span class="fu-tag">fora da projeção</span></strong></div><small>${esc(item.reason)}</small></article>`).join('');
  fuEl('fuInvest').innerHTML=items||skipped?items+skipped:'<p class="ov-empty">Nenhuma renda fixa cadastrada. Em Investir, cadastre CDB, LCI ou Tesouro com a taxa para ver o rendimento projetado.</p>';
}
function fuRenderTable(data){
  fuEl('fuTableNote').textContent=data.settings.mode==='same_month'?'mês a mês':'média do ano';
  const row=(item,extra='')=>`<tr class="${item.balance<0?'is-neg':''}${extra}"><td>${esc(item.label)}</td><td>${esc(fuBrl(item.income))}</td><td>${esc(fuBrl(item.expenses))}</td><td>${esc(fuSigned(item.balance))}</td><td>${esc(item.yield?fuSigned(item.yield):'—')}</td><td>${esc(fuBrl(item.wealth))}</td></tr>`;
  const rows=data.months.map(item=>row({label:fuMonthShort(item.month),income:item.income,expenses:item.expenses.total,balance:item.balance,yield:item.yield_net,wealth:item.wealth}));
  const totals=data.totals;
  fuEl('fuRows').innerHTML=rows.join('')+row({label:'Ano',income:totals.income,expenses:totals.expenses.total,balance:totals.balance,yield:totals.yield_net,wealth:totals.wealth_end},' fu-total');
}
function fuRenderWarnings(data){
  const severe=new Set(['no_history','very_short_history','no_income','deficit']);
  const notes=data.warnings.map(item=>`<p class="fu-note${item.code==='deficit'?' is-bad':severe.has(item.code)?' is-warn':''}">${esc(item.text)}${item.code==='deficit'&&item.months?` (${esc(item.months.map(fuMonthShort).join(', '))})`:''}</p>`);
  fuEl('fuWarnings').innerHTML=notes.join('');
}
function fuRender(data){
  const known=data.months.some(item=>item.month===fuState.settings.raiseFrom);
  if(!known&&fuState.settings.raiseFrom){fuState.settings.raiseFrom='';fuSaveSettings()}
  fuFillMonths(data.months,fuState.settings.raiseFrom||data.settings.raise_from);
  fuSyncControls();
  if(known&&Number(data.settings.salary_raise)>0&&data.settings.raise_from!==fuState.settings.raiseFrom)fuSchedule(0);
  fuRenderSummary(data);fuRenderBars(data.months);fuRenderWealth(data);fuRenderSpend(data);fuRenderInvest(data);fuRenderTable(data);fuRenderWarnings(data);
}

(function(){
  if(!fuPanel)return;
  fuLoadSettings();fuSyncControls();
  document.querySelectorAll('[data-fu-mode]').forEach(button=>button.addEventListener('click',()=>{fuState.settings.mode=button.dataset.fuMode;fuSaveSettings();fuSyncControls();fuSchedule(0)}));
  fuEl('fuRaise').addEventListener('input',event=>{fuState.settings.raise=event.target.value;fuSaveSettings();fuSchedule()});
  fuEl('fuSurplus').addEventListener('input',event=>{fuState.settings.surplus=event.target.value;fuSaveSettings();fuSchedule()});
  fuEl('fuInflation').addEventListener('input',event=>{fuState.settings.inflation=event.target.value;fuSaveSettings();fuSchedule()});
  fuEl('fuRaiseFrom').addEventListener('change',event=>{fuState.settings.raiseFrom=event.target.value;fuSaveSettings();if(Number(String(fuState.settings.raise).replace(',','.'))>0)fuSchedule(0)});
  fuEl('fuReset').addEventListener('click',()=>{fuState.settings={...FU_DEFAULTS};fuSaveSettings();fuSyncControls();if(fuState.data)fuFillMonths(fuState.data.months,fuState.data.months[0].month);fuSchedule(0)});
  fuEl('fuFormError').addEventListener('click',event=>{if(event.target.closest('[data-fu-retry]'))loadFuture()});
  document.querySelector('.tab[data-panel="futurePanel"]')?.addEventListener('click',()=>{if(fuState.stale||!fuState.data)loadFuture()});
  ['finance-updated','bootstrap-loaded'].forEach(name=>document.addEventListener(name,()=>{fuState.stale=true;if(fuVisible())fuSchedule(200)}));
})();
