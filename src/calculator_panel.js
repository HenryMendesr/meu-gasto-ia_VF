// Juros: calculadora de juros compostos. O cálculo é feito no servidor (/api/calculator);
// aqui ficam os campos, o gráfico e os textos.
const CJ_STORAGE='juros.simulacao.v1';
const CJ_DEFAULTS={initial:'1.000,00',monthly:'500,00',term:'10',unit:'years',rate:'10',kind:'year',cdi:'',tax:'regressive',growth:'',inflation:'',timing:'end'};
const cjState={settings:{...CJ_DEFAULTS},data:null,seq:0,controller:null,timer:0};
const cjPanel=document.querySelector('#calculatorPanel');
const cjEl=id=>document.getElementById(id);
const cjBrl=value=>brl(Math.abs(value)<.005?0:value);
const cjCompact=new Intl.NumberFormat('pt-BR',{notation:'compact',maximumFractionDigits:1});
const cjPt=(value,digits=2)=>Number(value).toLocaleString('pt-BR',{maximumFractionDigits:digits});
const cjSpan=months=>{const years=Math.floor(months/12),rest=months%12;return [years?`${years} ${years===1?'ano':'anos'}`:'',rest?`${rest} ${rest===1?'mês':'meses'}`:''].filter(Boolean).join(' e ')};
const CJ_FIELDS=[['initial','cjInitial'],['monthly','cjMonthly'],['term','cjTerm'],['rate','cjRate'],['cdi','cjCdi'],['growth','cjGrowth'],['inflation','cjInflation']];
const CJ_HINT={year:'Taxa efetiva anual. Os juros do mês são a taxa equivalente.',month:'Taxa mensal. Em um ano vira (1 + taxa)¹² − 1.',cdi:'Percentual do CDI, por exemplo 110 para 110% do CDI.'};

function cjLoad(){
  try{
    const saved=JSON.parse(localStorage.getItem(CJ_STORAGE)||'null');
    if(saved&&typeof saved==='object'){
      const next={...CJ_DEFAULTS};
      Object.keys(CJ_DEFAULTS).forEach(key=>{if(typeof saved[key]==='string')next[key]=saved[key]});
      if(!['year','month','cdi'].includes(next.kind))next.kind='year';
      if(!['years','months'].includes(next.unit))next.unit='years';
      if(!['regressive','exempt'].includes(next.tax))next.tax='regressive';
      if(!['end','start'].includes(next.timing))next.timing='end';
      cjState.settings=next;
    }
  }catch(error){}
}
function cjSave(){try{localStorage.setItem(CJ_STORAGE,JSON.stringify(cjState.settings))}catch(error){}}
// "1.234,56" -> 1234.56; "10.5" -> 10.5; "1.000" -> 1000 (ponto de milhar)
function cjNumber(text){
  let raw=String(text??'').replace(/R\$|%|\s/g,'');
  if(!raw)return null;
  if(raw.includes(','))raw=raw.replace(/\./g,'').replace(',','.');
  else if(/^\d{1,3}(\.\d{3})+$/.test(raw))raw=raw.replace(/\./g,'');
  return /^\d*\.?\d+$|^\d+\.$/.test(raw)?Number(raw):NaN;
}
function cjSync(){
  const s=cjState.settings;
  CJ_FIELDS.forEach(([key,id])=>{const input=cjEl(id);if(document.activeElement!==input)input.value=s[key]});
  cjEl('cjTermUnit').value=s.unit;cjEl('cjTax').value=s.tax;cjEl('cjTiming').value=s.timing;
  document.querySelectorAll('[data-cj-kind]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.cjKind===s.kind)));
  cjEl('cjRateHint').textContent=CJ_HINT[s.kind];
  cjEl('cjRate').placeholder=s.kind==='cdi'?'100':s.kind==='month'?'0,8':'10';
  cjEl('cjCdiField').hidden=s.kind!=='cdi';
}
function cjFormError(message,retry){
  const box=cjEl('cjFormError');
  box.hidden=!message;box.replaceChildren();
  if(!message)return;
  box.append(message);
  if(retry){const button=document.createElement('button');button.type='button';button.className='ov-link';button.dataset.cjRetry='1';button.textContent=' Tentar de novo';box.append(button)}
}
function cjPayload(){
  const s=cjState.settings;
  const read=(key,label,{max,required=false,integer=false}={})=>{
    const value=cjNumber(s[key]);
    if(value===null){if(required)throw Error(`${label}: preencha o campo.`);return 0}
    if(!Number.isFinite(value)||value<0||(max!==undefined&&value>max)||(integer&&!Number.isInteger(value)))throw Error(`${label}: informe ${integer?'um número inteiro':'um número'} ${max!==undefined?`entre 0 e ${max}`:'a partir de 0'}.`);
    return value;
  };
  const initial=read('initial','Valor inicial',{max:100000000}),monthly=read('monthly','Aporte mensal',{max:10000000});
  if(initial+monthly<=0)throw Error('Informe um valor inicial ou um aporte mensal.');
  const term=read('term','Prazo',{required:true,integer:true,max:s.unit==='years'?50:600});
  const totalMonths=s.unit==='years'?term*12:term;
  if(totalMonths<1||totalMonths>600)throw Error('Prazo: escolha de 1 mês a 50 anos.');
  const rateMax={year:100,month:10,cdi:300}[s.kind];
  const rate=read('rate',s.kind==='cdi'?'Percentual do CDI':'Taxa',{required:true,max:rateMax});
  const payload={initial,monthly,years:Math.floor(totalMonths/12),extra_months:totalMonths%12,rate,rate_kind:s.kind,tax:s.tax,timing:s.timing,
    contribution_growth:read('growth','Reajuste do aporte',{max:100}),inflation:read('inflation','Inflação',{max:100})};
  if(s.kind==='cdi'&&String(s.cdi).trim())payload.cdi=read('cdi','CDI anual',{max:100});
  return payload;
}
async function cjLoadResult(){
  let payload;
  try{payload=cjPayload()}catch(error){cjFormError(error.message);return}
  cjFormError('');
  const seq=++cjState.seq;
  cjState.controller?.abort();
  const controller=cjState.controller=new AbortController();
  cjEl('cjResults').setAttribute('aria-busy','true');
  try{
    const response=await fetch('/api/calculator',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),cache:'no-store',signal:controller.signal});
    if(response.status===401){location.href='/login';return}
    const body=await response.json().catch(()=>({}));
    if(seq!==cjState.seq)return;
    if(!response.ok||!body.ok)throw Error(body.error||'Não foi possível calcular a simulação.');
    cjState.data=body;
    cjRender(body);
    cjEl('cjResults').setAttribute('aria-busy','false');
  }catch(error){
    if(error.name==='AbortError'||seq!==cjState.seq)return;
    cjEl('cjResults').setAttribute('aria-busy','false');
    cjFormError(error.message||'Não foi possível calcular a simulação.',true);
  }
}
function cjSchedule(delay=350){clearTimeout(cjState.timer);cjState.timer=setTimeout(cjLoadResult,delay)}

function cjTicks(max){
  const rough=max/4,power=10**Math.floor(Math.log10(rough||1)),step=[1,2,2.5,5,10].map(m=>m*power).find(value=>value>=rough)||power;
  const top=Math.ceil(max/step)*step;
  return {top:top||1,ticks:Array.from({length:Math.round(top/step)+1},(_,i)=>i*step)};
}
function cjChartAxisLabel(month,last){
  if(month===0)return 'hoje';
  if(month%12===0)return `${month/12} ${month/12===1?'ano':'anos'}`;
  return cjSpan(last);
}
function cjRenderChart(data){
  const points=data.points,last=points[points.length-1],lastMonth=last.month;
  const narrow=(cjEl('cjChart').clientWidth||640)<480;
  cjEl('cjChart').classList.toggle('is-narrow',narrow);
  const W=narrow?400:640,H=narrow?310:270,left=narrow?52:58,right=16,top=16,bottom=30,width=W-left-right,height=H-top-bottom;
  const {top:ceiling,ticks}=cjTicks(Math.max(1,last.net,last.invested,last.gross));
  const x=month=>left+width*month/lastMonth,y=value=>top+height-value/ceiling*height;
  const line=key=>points.map((point,index)=>`${index?'L':'M'}${x(point.month).toFixed(1)} ${y(point[key]).toFixed(1)}`).join(' ');
  const area=`${line('net')} L${x(lastMonth).toFixed(1)} ${top+height} L${x(0).toFixed(1)} ${top+height} Z`;
  const grid=ticks.map(value=>`<line class="fu-grid" x1="${left}" x2="${W-right}" y1="${y(value)}" y2="${y(value)}"/><text class="ov-axis" x="${left-6}" y="${y(value)+4}" text-anchor="end">${esc(cjCompact.format(value))}</text>`).join('');
  const marks=lastMonth<=12?[0,lastMonth]:[0,...Array.from({length:3},(_,i)=>Math.round(lastMonth*(i+1)/4/12)*12).filter((month,i,list)=>month>0&&month<lastMonth&&list.indexOf(month)===i),lastMonth];
  const gap=lastMonth*(narrow?.24:.14);
  const shown=marks.filter((month,index)=>index===0||month===lastMonth||(month-marks[0]>=gap&&lastMonth-month>=gap));
  const labels=shown.map(month=>`<text class="ov-axis" x="${x(month)}" y="${H-9}" text-anchor="${month===0?'start':month===lastMonth?'end':'middle'}">${esc(cjChartAxisLabel(month,lastMonth))}</text>`).join('');
  cjEl('cjChart').innerHTML=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Em ${esc(cjSpan(lastMonth))} você investe ${esc(cjBrl(last.invested))} e termina com ${esc(cjBrl(last.net))} líquidos">${grid}<line class="ov-base" x1="${left}" x2="${W-right}" y1="${top+height}" y2="${top+height}"/><path class="fu-line-area" d="${area}"/><path class="cj-inv-line" d="${line('invested')}"/><path class="ov-line" d="${line('net')}"/><line class="cj-cursor" x1="0" x2="0" y1="${top}" y2="${top+height}"/><circle class="cj-point" r="5" cx="0" cy="0"/><circle class="ov-dot" cx="${x(lastMonth)}" cy="${y(last.net)}" r="5"/>${labels}</svg><div class="cj-tip" role="presentation"></div>`;
  const box=cjEl('cjChart'),svg=box.querySelector('svg'),tip=box.querySelector('.cj-tip'),cursor=box.querySelector('.cj-cursor'),dot=box.querySelector('.cj-point');
  const show=event=>{
    const rect=svg.getBoundingClientRect();if(!rect.width)return;
    const svgX=(event.clientX-rect.left)/rect.width*W;
    const month=Math.min(lastMonth,Math.max(0,(svgX-left)/width*lastMonth));
    const point=points.reduce((best,item)=>Math.abs(item.month-month)<Math.abs(best.month-month)?item:best,points[0]);
    cursor.setAttribute('x1',x(point.month));cursor.setAttribute('x2',x(point.month));
    dot.setAttribute('cx',x(point.month));dot.setAttribute('cy',y(point.net));
    tip.innerHTML=`<b>${esc(point.month?cjSpan(point.month):'Hoje')}</b><span>Líquido <strong>${esc(cjBrl(point.net))}</strong></span><span>Investido <strong>${esc(cjBrl(point.invested))}</strong></span><span>Juros <strong>${esc(cjBrl(point.gain_net))}</strong></span>`;
    box.classList.add('is-active');
    const scale=rect.width/W,wanted=x(point.month)*scale+12,room=rect.width-tip.offsetWidth-4;
    tip.style.left=`${Math.max(4,wanted>room?x(point.month)*scale-tip.offsetWidth-12:wanted)}px`;
  };
  box.onpointermove=show;box.onpointerdown=show;
  box.onpointerleave=()=>box.classList.remove('is-active');box.onpointercancel=box.onpointerleave;
}
function cjRender(data){
  const s=data.summary;
  const status=cjEl('cjStatus');status.textContent=cjSpan(s.months);status.className='ov-status is-good';
  cjEl('cjTotal').textContent=cjBrl(s.net);
  cjEl('cjTotalNote').textContent=s.real_net!==null?`Em valor de hoje: ${cjBrl(s.real_net)}, descontando a inflação.`:`Bruto de ${cjBrl(s.gross)}${s.tax>0?`, menos ${cjBrl(s.tax)} de IR no resgate`:' (sem imposto)'}.`;
  const rateText=`${cjPt(s.annual_rate)}% ao ano`;
  cjEl('cjRateChip').textContent=rateText;cjEl('cjRateChip').title=`${cjPt(s.monthly_rate,4)}% ao mês`;
  cjEl('cjInvested').textContent=cjBrl(s.invested);
  const initial=cjNumber(cjState.settings.initial)||0,monthly=cjNumber(cjState.settings.monthly)||0;
  cjEl('cjInvestedNote').textContent=[initial>0?`${cjBrl(initial)} no início`:'',monthly>0?`${cjBrl(monthly)} por mês${s.final_contribution>monthly+.005?` (chega a ${cjBrl(s.final_contribution)})`:''}`:''].filter(Boolean).join(' + ')||'—';
  cjEl('cjGain').textContent=(s.gain_net>=.005?'+\u00a0':'')+cjBrl(s.gain_net);
  cjEl('cjGainNote').textContent=s.invested>0?`${cjPt(s.gain_net/s.invested*100,1)}% sobre o investido · bruto ${cjBrl(s.gain_gross)}`:'—';
  cjEl('cjTaxValue').textContent=cjBrl(s.tax);
  cjEl('cjTaxNote').textContent=cjState.settings.tax==='exempt'?'Aplicação isenta de IR':s.gain_gross>0?`${cjPt(s.tax/s.gain_gross*100,1)}% dos juros brutos`:'—';
  cjRenderChart(data);
  cjEl('cjTableNote').textContent=cjSpan(s.months);
  const label=row=>Number.isInteger(row.year)?String(row.year):cjSpan(row.month);
  cjEl('cjRows').innerHTML=data.yearly.map(row=>`<tr><td>${esc(label(row))}</td><td>${esc(cjBrl(row.invested))}</td><td>${esc(cjBrl(row.gain_net))}</td><td>${esc(cjBrl(row.tax))}</td><td>${esc(cjBrl(row.net))}</td></tr>`).join('');
  cjEl('cjNotes').innerHTML=data.notes.map(text=>`<p class="fu-note">${esc(text)}</p>`).join('');
}

(function(){
  if(!cjPanel)return;
  cjLoad();cjSync();
  const edit=(key,id)=>cjEl(id).addEventListener('input',event=>{cjState.settings[key]=event.target.value;cjSave();cjSchedule()});
  CJ_FIELDS.forEach(([key,id])=>edit(key,id));
  [['unit','cjTermUnit'],['tax','cjTax'],['timing','cjTiming']].forEach(([key,id])=>cjEl(id).addEventListener('change',event=>{cjState.settings[key]=event.target.value;cjSave();cjSync();cjSchedule(0)}));
  document.querySelectorAll('[data-cj-kind]').forEach(button=>button.addEventListener('click',()=>{
    if(cjState.settings.kind===button.dataset.cjKind)return;
    cjState.settings.kind=button.dataset.cjKind;
    cjState.settings.rate={year:'10',month:'0,8',cdi:'100'}[cjState.settings.kind];
    cjSave();cjSync();cjSchedule(0);
  }));
  cjEl('cjForm').addEventListener('submit',event=>{event.preventDefault();cjSchedule(0)});
  cjEl('cjReset').addEventListener('click',()=>{cjState.settings={...CJ_DEFAULTS};cjSave();cjSync();cjSchedule(0)});
  cjEl('cjFormError').addEventListener('click',event=>{if(event.target.closest('[data-cj-retry]'))cjLoadResult()});
  document.querySelector('.tab[data-panel="calculatorPanel"]')?.addEventListener('click',()=>{if(!cjState.data)cjLoadResult()});
  // com 9 abas o menu do celular rola: mantém a aba aberta à vista
  document.querySelector('nav.tabs')?.addEventListener('click',event=>{const tab=event.target.closest('.tab');if(tab)setTimeout(()=>tab.scrollIntoView({inline:'center',block:'nearest'}),0)});
})();
