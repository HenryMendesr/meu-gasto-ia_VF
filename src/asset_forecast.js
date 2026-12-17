// Gráfico "Quanto vai render" no detalhe de cada renda fixa, logo abaixo do histórico.
// Os valores vêm de GET /api/investments/outlook (curva mês a mês calculada no servidor).
const assetForecast={cache:new Map(),requests:new Map()};
const ASSET_FORECAST_YEARS=[1,3,5,10,20,30];
function assetForecastData(years){
 const key=years+'|'+forecastSignature();
 if(assetForecast.cache.has(key))return Promise.resolve(assetForecast.cache.get(key));
 if(assetForecast.requests.has(key))return assetForecast.requests.get(key);
 const request=fetch('/api/investments/outlook?years='+years,{cache:'no-store'}).then(async response=>{
  if(response.status===401){location.href='/login';throw Error('Entre de novo para continuar.')}
  const result=await response.json().catch(()=>({}));
  if(!response.ok||!result.ok)throw Error(result.error||'Não foi possível projetar.');
  assetForecast.cache.clear();assetForecast.cache.set(key,result);return result;
 }).finally(()=>assetForecast.requests.delete(key));
 assetForecast.requests.set(key,request);return request;
}
function assetForecastCard(position,item,years){
 const curve=item.curve||[];if(curve.length<2)return '';
 const compact=matchMedia('(max-width:600px)').matches,width=compact?520:960,height=compact?310:300,left=12,right=compact?80:88,top=24,bottom=40;
 const start=Date.parse(curve[0].date),end=Date.parse(curve.at(-1).date),span=Math.max(1,end-start);
 const principal=item.principal,values=curve.flatMap(point=>[point.gross,point.net]).concat(principal);
 const lo=Math.min(...values),hi=Math.max(...values),pad=(hi-lo||1)*.08,min=Math.max(0,lo-pad),max=hi+pad;
 const x=point=>left+(Date.parse(point.date)-start)/span*(width-left-right),y=value=>top+(max-value)/(max-min||1)*(height-top-bottom),floor=height-bottom;
 const line=key=>curve.map((point,index)=>`${index?'L':'M'} ${x(point).toFixed(2)} ${y(point[key]).toFixed(2)}`).join(' ');
 const axis=Array.from({length:4},(_,index)=>{const value=max-(max-min)*index/3,py=y(value);return `<line class="ad-grid" x1="${left}" y1="${py}" x2="${width-right}" y2="${py}"/><text class="ad-axis-value" x="${width-right+12}" y="${py+4}">${iEsc(assetAxisMoney(value))}</text>`}).join('');
 const labels=[curve[0],curve[Math.floor((curve.length-1)/2)],curve.at(-1)].map((point,index)=>`<text class="ad-axis-date" x="${x(point)}" y="${height-10}" text-anchor="${index===0?'start':index===2?'end':'middle'}">${iEsc(index===0?'hoje':new Date(point.date+'T12:00:00').toLocaleDateString('pt-BR',{month:'short'}).replace(/\./g,'')+'/'+point.date.slice(2,4))}</text>`).join('');
 const last=curve.at(-1),row=item.rows[0],gradient='asset-fill-'+(++assetChartSerial);
 const maturity=item.maturity&&Date.parse(item.maturity.date)<end?`<line class="ad-baseline ad-maturity" x1="${x(item.maturity)}" y1="${top}" x2="${x(item.maturity)}" y2="${floor}"/><text class="ad-axis-date" x="${x(item.maturity)}" y="${top-8}" text-anchor="middle">vence</text>`:'';
 const periods=`<div class="ad-periods" role="group" aria-label="Prazo da projeção">${ASSET_FORECAST_YEARS.map(option=>`<button type="button" data-forecast-years="${option}" data-asset-id="${iEsc(position.id)}" aria-pressed="${option===years}" title="${forecastLabel(option)}">${option}A</button>`).join('')}</div>`;
 const tiles=[['Saldo hoje',brl(item.today?item.today.gross:principal),'Valor bruto estimado'],[`Em ${forecastLabel(years)}`,brl(row.net),'Líquido, depois de IR e IOF'],['Ganho líquido',(row.gain_net>=0?'+ ':'')+brl(row.gain_net),percent(principal?row.gain_net/principal*100:0)+' sobre o aplicado',row.gain_net],['IR e IOF no resgate',row.tax?brl(row.tax):item.exempt?'Isento':'—',item.exempt?'LCI, LCA e incentivadas':'Descontados do bruto de '+brl(row.gross)]];
 const notes=[...(item.notes||[])].join(' ');
 return `<section class="ad-card ad-forecast" style="--ad-accent:#83d8b1" data-forecast-card="${iEsc(position.id)}"><div class="ad-header"><div class="ad-identity"><span class="ad-asset-mark" aria-hidden="true">→</span><div><h3>Quanto vai render</h3><p>${iEsc(item.rate)} · mantendo a taxa atual</p></div></div></div><div class="ad-price-toolbar"><div class="ad-price-block"><span class="ad-kicker">Líquido em ${forecastLabel(years)}</span><strong class="ad-main-value">${brl(row.net)}</strong><div class="ad-period-result"><span class="ad-change is-up">${row.gain_net>=0?'+ ':''}${brl(row.gain_net)}</span><span>até ${date(last.date)}</span></div></div>${periods}</div><div class="interactive-asset-chart ad-chart" tabindex="0" role="group" aria-label="Projeção de ${iEsc(position.name||'')}. Toque ou use as setas para consultar as datas."><svg class="asset-chart ad-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Valor bruto e líquido projetados"><defs><linearGradient id="${gradient}" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#83d8b1" stop-opacity=".18"/><stop offset="100%" stop-color="#83d8b1" stop-opacity="0"/></linearGradient></defs>${axis}<path d="${line('net')} L ${x(last)} ${floor} L ${x(curve[0])} ${floor} Z" fill="url(#${gradient})"/><line class="ad-baseline" x1="${left}" y1="${y(principal)}" x2="${width-right}" y2="${y(principal)}"/>${maturity}<path class="ad-gross-line" d="${line('gross')}"/><path class="ad-price-line" d="${line('net')}"/><circle class="ad-last-point" cx="${x(last)}" cy="${y(last.net)}" r="3.5"/>${labels}<g class="chart-cursor ad-cursor" visibility="hidden"><line y1="${top}" y2="${floor}"/><circle r="4.5"/></g></svg><div class="ad-tooltip" hidden role="status"><span></span><strong></strong></div></div><div class="ad-chart-footer"><div class="ad-legend"><span><i class="ad-legend-price"></i>Líquido</span><span><i class="ad-legend-gross"></i>Bruto</span><span><i class="ad-legend-baseline"></i>Valor aplicado · ${brl(principal)}</span></div><span class="ad-chart-hint">Toque ou passe o mouse para consultar</span></div><div class="ad-position"><div class="ad-stat-grid">${tiles.map(([label,amount,note,result])=>`<div class="ad-stat"><span>${label}</span><strong ${result!=null?`class="${result>=0?'positive':'negative'}"`:''}>${amount}</strong><small>${iEsc(note)}</small></div>`).join('')}</div></div><p class="ad-footnote">${iEsc(notes)} É uma estimativa, não garantia.</p></section>`;
}
function bindAssetForecast(card,item,years){
 const wrapper=card.querySelector('.ad-chart'),svg=wrapper?.querySelector('svg'),curve=item.curve||[];if(!svg||curve.length<2)return;
 const tooltip=wrapper.querySelector('.ad-tooltip'),cursor=svg.querySelector('.ad-cursor'),view=svg.viewBox.baseVal,left=12,right=view.width===520?80:88;
 const start=Date.parse(curve[0].date),end=Date.parse(curve.at(-1).date);
 function show(event){
  const matrix=svg.getScreenCTM();if(!matrix)return;const point=svg.createSVGPoint();point.x=event.clientX;point.y=event.clientY;
  const local=point.matrixTransform(matrix.inverse()),target=start+Math.max(0,Math.min(1,(local.x-left)/(view.width-left-right)))*(end-start);
  let nearest=curve[0];curve.forEach(entry=>{if(Math.abs(Date.parse(entry.date)-target)<Math.abs(Date.parse(nearest.date)-target))nearest=entry});
  const px=left+(Date.parse(nearest.date)-start)/(end-start)*(view.width-left-right);
  cursor.setAttribute('visibility','visible');cursor.querySelector('line').setAttribute('x1',px);cursor.querySelector('line').setAttribute('x2',px);
  tooltip.hidden=false;tooltip.firstElementChild.textContent=`${date(nearest.date)} · bruto ${brl(nearest.gross)}`;tooltip.lastElementChild.textContent=brl(nearest.net)+' líquidos';
  const percent=px/view.width*100;tooltip.style.left=`${Math.max(18,Math.min(82,percent))}%`;tooltip.style.top='8px';tooltip.style.transform='translateX(-50%)';
 }
 function hide(){cursor.setAttribute('visibility','hidden');tooltip.hidden=true}
 wrapper.addEventListener('pointermove',show);wrapper.addEventListener('pointerdown',show);wrapper.addEventListener('pointerleave',hide);
}
async function attachAssetForecast(id){
 const position=(portfolio.investments||[]).find(entry=>entry.id===id);
 const container=document.querySelector(`[data-investment-detail="${id}"] .asset-detail`);
 if(!position||variableTypes.has(position.type)||!container)return;
 container.querySelector('.ad-forecast-host')?.remove();
 const host=document.createElement('div');host.className='ad-forecast-host';host.innerHTML='<div class="ad-skeleton ad-forecast-loading" role="status"><span>Calculando quanto vai render…</span></div>';container.append(host);
 try{
  const years=forecastState.years,data=await assetForecastData(years);
  if(!host.isConnected)return;
  const item=data.items.find(entry=>entry.id===id),skipped=data.skipped.find(entry=>entry.id===id);
  if(!item){host.innerHTML=skipped?`<p class="ad-footnote">Sem projeção: ${iEsc(skipped.reason)}</p>`:'';return}
  host.innerHTML=assetForecastCard({...position,name:investmentLabel(position)},item,years);
  bindAssetForecast(host.querySelector('.ad-forecast'),item,years);
 }catch(error){if(host.isConnected)host.innerHTML=`<p class="ad-footnote">Sem projeção: ${iEsc(error.message)}</p>`}
}
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-forecast-years]');if(!button)return;
 const years=Number(button.dataset.forecastYears);if(!Number.isInteger(years))return;
 forecastState.years=years;try{localStorage.setItem('investir.prazo',String(years))}catch(error){}
 const select=document.querySelector('#forecastYears');if(select)select.value=String(years);
 scheduleForecast(true);attachAssetForecast(button.dataset.assetId);
});
{const baseLoad=loadAssetHistory;loadAssetHistory=async function(...args){const result=await baseLoad.apply(this,args);attachAssetForecast(args[0]);return result}}
