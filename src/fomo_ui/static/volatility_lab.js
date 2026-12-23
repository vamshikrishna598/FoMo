const volLab={
  tab:0,ticker:'',model:'svi',requestId:0,
  overview:null,surfaces:null,smile:null,term:null,calibration:null,
  diagnostics:null,research:null,loading:false,maturityChosen:false
};
const volTabs=['Market Overview','Volatility Surface','Smile & Skew','Term Structure','Model Calibration','Diagnostics','Volatility Research'];

function showVolatilityLab(){
  $('main').hidden=true;
  $('volatilityLab').hidden=false;
  loadVolatilityTab();
}

function renderVolatilityLab(){
  const model=volLab.model||'svi',tab=volLab.tab;
  $('volatilityLab').innerHTML=
    '<div class="row title"><div><small>Quantitative research &nbsp; / &nbsp; <span class="green">Volatility Lab</span></small><h1>Volatility Lab</h1></div>'+
    '<div class="row"><button onclick="exportVolatilityCsv()">↓ Export CSV</button><button class="primary" onclick="fullscreenVolLab()">Fullscreen chart</button></div></div>'+
    '<section><div class="toolbar"><label>Ticker<input id="volTicker" list="tickers" value="'+escapeHtml(volLab.ticker)+'"></label>'+
    '<label>Volatility model<select id="volModelLab">'+['svi','linear','heston','dupire'].map(x=>'<option value="'+x+'" '+(x===model?'selected':'')+'>'+x.toUpperCase()+'</option>').join('')+'</select></label>'+
    '<label>Maturity<select id="volMaturity">'+maturityOptions()+'</select></label>'+
    '<button onclick="recalibrateVolLab()">Refresh market data &amp; refit</button>'+
    '<small id="volTimes">Volatility · '+escapeHtml(volLab.ticker)+'</small></div></section>'+
    '<nav id="volSubtabs"></nav><div id="volContent"></div>';
  $('volSubtabs').innerHTML=[0,2,3,1].map(index=>
    '<button class="'+(index===tab?'on':'')+'" onclick="volLab.tab='+index+';loadVolatilityTab()">'+volTabs[index]+'</button>').join('');
  $('volModelLab').closest('label').hidden=![1,2].includes(tab);
  $('volMaturity').closest('label').hidden=tab!==2;
  $('volTicker').oninput=debounceVolTicker;
  $('volModelLab').onchange=()=>{volLab.model=$('volModelLab').value;loadVolatilityTab()};
  $('volMaturity').onchange=()=>{volLab.maturityChosen=true;volLab.days=+$('volMaturity').value;loadVolatilityTab()};
  renderVolContent();
}

function maturityOptions(){
  const days=volLab.overview?.available_maturities||[7,14,30,60,90,180,270,365];
  const selected=volLab.days||days.reduce((best,day)=>
    Math.abs(day-30)<Math.abs(best-30)?day:best,days[0]);
  return days.map(day=>'<option value="'+day+'" '+(day===selected?'selected':'')+'>'+day+'d</option>').join('');
}

// A pending request and a completed response share the same cache entry.
// A refresh replaces the entire generation, so old work cannot populate the new one.
const volBooks=new Map();
let equitySymbol='';
function volBook(symbol,fresh=false){
  let book=volBooks.get(symbol);
  if(!book||fresh||Date.now()>=book.expires){
    if(book)book.controller.abort();
    book={symbol,expires:Date.now()+300000,controller:new AbortController(),jobs:new Map()};
    volBooks.set(symbol,book);
    if(volBooks.size>4){
      const key=[...volBooks.keys()].find(k=>k!==symbol&&k!==volLab.ticker);
      volBooks.get(key).controller.abort();volBooks.delete(key);
    }
  }
  return book;
}
function volData(book,view,model='svi',day=30,refresh=false){
  const key=['overview','surface/'+model,'smile/'+model+'/'+day,'term'][view];
  if(book.jobs.has(key))return book.jobs.get(key);
  const ticker=encodeURIComponent(book.symbol),signal=book.controller.signal;
  const path=['overview?ticker='+ticker+'&period=1y&refresh='+refresh,
    'surface?ticker='+ticker,'smile?ticker='+ticker+'&days='+day+'&model='+model+'&points=81',
    'term?ticker='+ticker+'&log_moneyness=0'][view];
  const options=view===1?{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({model,points_per_smile:41}),signal}:{signal};
  const task=volFetch('/api/volatility/'+path,options).then(value=>{
    if(view===0){
      book.overview=value;
      const age=value.market?.cache_age_seconds||0;
      book.expires=Math.min(book.expires,Date.now()+Math.max(0,300-age)*1000);
    }
    return value;
  }).catch(e=>{book.jobs.delete(key);throw e});
  book.jobs.set(key,task);
  if(book.jobs.size>24){
    const old=[...book.jobs.keys()].find(k=>k.startsWith('smile/')&&k!==key);
    if(old)book.jobs.delete(old);
  }
  return task;
}
function closestDay(data){
  const days=data.available_maturities||[];
  return days.reduce((a,b)=>Math.abs(b-30)<Math.abs(a-30)?b:a,days[0]||30);
}
function prepareVol(book,model){
  if(book.controller.signal.aborted)return;
  const run=(tab,day)=>volData(book,tab,model,day).catch(()=>null);
  run(1);run(3);
  run(0).then(data=>{if(data&&!book.controller.signal.aborted)run(2,closestDay(data))});
}
function resetVolTicker(symbol){
  clearTimeout(volLab.timer);
  ++volLab.requestId;
  Object.assign(volLab,{ticker:symbol,overview:null,surfaces:null,smile:null,term:null,
    loading:false,error:null,days:null,maturityChosen:false});
}
function followEquity(symbol,refresh=false){
  if(!symbol||isManual())return;
  symbol=symbol.trim().toUpperCase();
  if(symbol!==equitySymbol||refresh){
    equitySymbol=symbol;resetVolTicker(symbol);
  }
  const book=volBook(symbol,refresh);
  prepareVol(book,'svi');
  if(state.tab===1&&volLab.ticker===symbol)loadVolatilityTab();
}
function debounceVolTicker(){
  clearTimeout(volLab.timer);
  const value=$('volTicker').value.trim().toUpperCase();
  ++volLab.requestId;
  volLab.timer=setTimeout(()=>{
    if(!value){$('volTicker').value=volLab.ticker;return}
    resetVolTicker(value);loadVolatilityTab();
  },350);
}
async function loadVolatilityTab(refresh=false){
  const id=++volLab.requestId,tab=volLab.tab,model=volLab.model||'svi';
  const book=volBook(volLab.ticker,refresh);
  volLab.loading=true;volLab.error=null;
  renderVolatilityLab();
  try{
    if(refresh)book.refreshing=true;
    const overview=volData(book,0,model,30,refresh);
    if(refresh)overview.then(()=>{book.refreshing=false},()=>{book.refreshing=false});
    if(book.refreshing&&!refresh)await overview;
    if(!refresh)prepareVol(book,model);
    // A cached surface or term structure can render before price history arrives.
    if(!refresh&&!book.refreshing&&(tab===1||tab===3)){
      const result=await volData(book,tab,model);
      if(id!==volLab.requestId)return;
      volLab.overview=book.overview||null;
      volLab[tab===1?'surfaces':'term']=result;
      if(!book.overview)overview.then(data=>{
        if(id!==volLab.requestId)return;
        volLab.overview=data;showVolNotices($('volContent'));
      }).catch(()=>{});
      return;
    }
    const data=await overview;
    if(id!==volLab.requestId)return;
    if(refresh)prepareVol(book,model);
    volLab.overview=data;
    if(!volLab.maturityChosen||!data.available_maturities?.includes(volLab.days))volLab.days=closestDay(data);
    const result=await volData(book,tab,model,volLab.days);
    if(id!==volLab.requestId)return;
    volLab[['overview','surfaces','smile','term'][tab]]=result;
  }catch(error){
    if(id===volLab.requestId)volLab.error=error.message;
  }finally{
    if(id===volLab.requestId){volLab.loading=false;renderVolatilityLab()}
  }
}
async function volFetch(url,options,query=''){
  if(query)url+=url.includes('?')?query:'?'+query.slice(1);
  const response=await fetch(url,options);
  const result=await response.json();
  if(!response.ok)throw Error(Array.isArray(result.detail)?result.detail.map(x=>x.msg).join(' · '):result.detail);
  return result;
}

function renderVolContent(){
  const target=$('volContent');if(!target)return;
  if(volLab.loading){target.innerHTML='<div class="warn-small loading">Loading '+volTabs[volLab.tab]+'…</div>';return}
  if(volLab.error){target.innerHTML='<div class="error">'+escapeHtml(volLab.error)+'</div>';return}
  if(volLab.tab===0)renderVolOverview();
  else if(volLab.tab===1)renderVolSurface();
  else if(volLab.tab===2)renderVolSmile();
  else if(volLab.tab===3)renderVolTerm();
  else if(volLab.tab===4)renderVolCalibration();
  else if(volLab.tab===5)renderVolDiagnostics();
  else renderVolResearch();
  showVolNotices(target);
}
function showVolNotices(target){
  for(const message of volLab.overview?.svi_notices||[]){
    const warning=document.createElement('div');
    warning.className='warn-small';
    warning.textContent=String(message).replace(/(strike=)([0-9.]+)/g,(_,k,v)=>k+fmt(v,2));
    target.prepend(warning);
  }
}

function volKpis(data){
  const market=data?.market||{},history=data?.history||{};
  return metrics([
    ['Spot',stock(market.spot),'Snapshot'],['30D ATM IV',data?.current_atm_iv==null?'—':percent(data.current_atm_iv,2),'SVI / interpolated'],
    ['20D realized vol',history.current_20d==null?'—':percent(history.current_20d,2),'252-day annualization'],
    ['IV − RV',data?.current_atm_iv==null||history.current_20d==null?'—':fmt((data.current_atm_iv-history.current_20d)*100,2)+' pts','30D implied vs 20D realized'],

  ]);
}
function renderVolOverview(){
  const data=volLab.overview;if(!data){$('volContent').innerHTML='<section>Loading…</section>';return}
  const history=data.history||{};
  let html=volKpis(data)+(history.status==='UNAVAILABLE'?'<section>Price history unavailable. Implied volatility uses the current snapshot.</section>':'<div class="marketPair">'+
    plotContainer('Historical price','Adjusted close')+
    plotContainer('Rolling 20-day realized volatility','Annualized volatility')+
    '</div>'+table('Implied expected moves',['Horizon','Volatility','Move $','Move %','Lower','Upper'],
      Object.values(history.expected_moves||{}).map(row=>[row.days+'d',percent(row.volatility,2),stock(row.dollars),percent(row.percent,2),stock(row.lower),stock(row.upper)])));
  if(data.market?.discount_curve)html+='<details><summary>Rates and dividend assumptions</summary>'+marketDataDiagnostics({
    ...data.market,
    curve_basis:'USD Treasury CMT/par discounting proxy; not an OIS curve',
    warnings:data.market.discount_curve?.warnings||[]
  });
  $('volContent').innerHTML=html+(data.market?.discount_curve?'</details>':'');
  linePlot('Historical price',history.prices?.map(x=>x.date),history.prices?.map(x=>x.close),stock);
  linePlot('Rolling 20-day realized volatility',history.rolling_20d?.map(x=>x.date),history.rolling_20d?.map(x=>x.volatility),x=>percent(x,2));
  if(data.market?.discount_curve)$('volContent').lastElementChild.ontoggle=e=>{if(e.target.open)drawMarketDataDiagnostics($('volContent'),data.market)};
}

function plotContainer(title,subtitle){
  return '<section class="night"><div class="row"><h2>'+title+'</h2><small>'+subtitle+'</small></div><div class="plot" id="'+plotId(title)+'"></div></section>';
}
function plotId(value){return 'plot-'+value.toLowerCase().replace(/[^a-z0-9]+/g,'-')}
function linePlot(title,labels,values,formatter){
  const target=$(plotId(title));if(!target||!values?.length)return;
  const isVol=title!=='Historical price';
  Plotly.react(target,[{
    x:labels,y:values,type:'scatter',mode:'lines',
    line:{color:'#56e6c4',width:2.8},hovertemplate:isVol?'%{x}<br>%{y:.2%}<extra></extra>':'%{x}<br>$%{y:.2f}<extra></extra>'
  }],{
    paper_bgcolor:'#102339',plot_bgcolor:'#102339',font:{family:'Inter, Segoe UI, sans-serif',size:13,color:'#dbe8f3'},
    margin:{l:60,r:25,t:28,b:55},xaxis:{gridcolor:'#294258'},yaxis:{gridcolor:'#294258',tickformat:isVol?'.1%':'$.2f'},
  },{responsive:true,displaylogo:false});
}

function renderVolSurface(){
  const data=volLab.surfaces;if(!data){return}
  $('volContent').innerHTML=
    '<section><h2>'+escapeHtml(volLab.model.toUpperCase())+' volatility surface</h2><label>Display<select id="wingView"><option value="center">Near forward · |log(K/F)| ≤ 0.20</option><option value="all">Full range · expiry curves</option></select></label><div id="surfacePlot" class="plot"></div><small class="note" id="meshInfo"></small></section>'+
    '<details><summary>Observed quotes</summary>'+table('Observed points',['Days','Strike','Log-moneyness','Market IV'],(data.observed||[]).map(row=>[fmt(row.days,0),stock(row.strike),fmt(row.log_moneyness,4),percent(row.iv_mid,2)]))+'</details>';
  $('wingView').onchange=()=>drawVolSurface(data);
  drawVolSurface(data);
}
function drawVolSurface(data){
  const target=$('surfacePlot');if(!target)return;
  const valid=(data.grid||[]).filter(x=>Number.isFinite(x.days)&&Number.isFinite(x.log_moneyness)&&Number.isFinite(x.volatility));
  const full=$('wingView').value==='all';
  const quotes=(data.observed||[]).filter(x=>Number.isFinite(x.iv_mid));
  const observed=quotes.filter(x=>full||Math.abs(x.log_moneyness)<=.2);
  const plotVol=v=>Number((v*100).toFixed(6));
  const zValues=[...valid.filter(x=>full||Math.abs(x.log_moneyness)<=.2).map(r=>100*r.volatility),...observed.map(r=>100*r.iv_mid)];
  const zMin=Math.min(...zValues),zMax=Math.max(...zValues);
  const traces=[
    {
      type:'scatter3d',mode:'markers',name:'Fitted '+data.model.toUpperCase(),
      x:valid.map(x=>x.log_moneyness),y:valid.map(x=>x.days),z:valid.map(x=>x.volatility*100),
      marker:{size:3,color:valid.map(x=>x.volatility*100),colorscale:'Teal',opacity:.8},
      text:valid.map(x=>['Days '+x.days,'Strike '+stock(x.strike),'Forward '+stock(x.forward),'Log-moneyness '+fmt(x.log_moneyness,4),'IV '+percent(x.volatility,3)].join('<br>')),
      hoverinfo:'text'
    },
    {
      type:'scatter3d',mode:'markers',name:'Observed market',
      x:observed.map(x=>x.log_moneyness),y:observed.map(x=>x.days),z:observed.map(x=>plotVol(x.iv_mid)),
      marker:{size:2,color:'#d6dde4',opacity:.7},
      hoverinfo:'text',
      text:observed.map(x=>['Days '+x.days,'Strike '+stock(x.strike),'Forward '+stock(x.forward),'Market IV '+percent(x.iv_mid,3)].join('<br>'))
    }
  ];
  const grouped=new Map();
  for(const row of data.grid||[]){
    if(!grouped.has(row.days))grouped.set(row.days,[]);
    grouped.get(row.days).push(row);
  }
  const rows=[...grouped.values()].sort((a,b)=>a[0].days-b[0].days);
  rows.forEach(row=>row.sort((a,b)=>a.log_moneyness-b.log_moneyness));
  // Align strikes across expiries. Do not extrapolate or bridge missing fits.
  const levels=rows.map(row=>Array.from({length:101},(_,i)=>{
    const k=(i-50)/250;
    const j=row.findIndex(p=>p.log_moneyness>=k),a=row[j-1],b=row[j];
    let v=null;
    if(b && b.log_moneyness===k)v=b.volatility;
    else if(a&&b&&Number.isFinite(a.volatility)&&Number.isFinite(b.volatility)){
      const t=(k-a.log_moneyness)/(b.log_moneyness-a.log_moneyness);
      v=a.volatility+t*(b.volatility-a.volatility);
    }
    return {days:row[0].days,log_moneyness:k,volatility:v};
  }));
  const mesh=!full&&levels.some((row,i)=>i&&row.some((p,j)=>j&&
    [p,row[j-1],levels[i-1][j],levels[i-1][j-1]].every(q=>Number.isFinite(q.volatility))));
  $('meshInfo').textContent=(mesh?'Display interpolation at matching log-moneyness within each fitted range. Gaps indicate unsupported areas. ':'Separate fitted curves by expiry. ')+
    'White dots show '+observed.length+' of '+quotes.length+' quotes. '+(full?'':'Select Full range to inspect the wings. ')+'Pricing inputs are unchanged.';
  if(!mesh){
    const points=rows.flatMap(row=>[...row,null]).filter(p=>!p||full||Math.abs(p.log_moneyness)<=.2);
    traces[0]={type:'scatter3d',mode:'lines+markers',name:'Fit',connectgaps:false,
      x:points.map(p=>p?.log_moneyness??null),y:points.map(p=>p?.days??null),
      z:points.map(p=>Number.isFinite(p?.volatility)?plotVol(p.volatility):null),
      line:{color:'#59e0c1',width:4},marker:{size:2,color:'#59e0c1'},
      hovertemplate:'Log(K/F) %{x:.3f}<br>%{y} days<br>IV %{z:.2f}%<extra></extra>'};
  }else{
    const vols=levels.flat().map(r=>r.volatility).filter(Number.isFinite).map(v=>100*v);
    const lo=Math.min(...vols),hi=Math.max(...vols);
    const flat=vols.length&&hi-lo<.01;
    traces[0]={type:'surface',...(flat?{cmin:lo-.5,cmax:hi+.5}:{}),name:data.model.toUpperCase(),connectgaps:false,
      x:levels.map(rows=>rows.map(r=>r.log_moneyness)),
      y:levels.map(rows=>rows.map(r=>r.days)),
      z:levels.map(rows=>rows.map(r=>r.volatility==null?null:plotVol(r.volatility))),
      colorscale:'Viridis',opacity:.87,colorbar:{tickformat:'.2f',title:{text:'Vol %'},len:.75},
      hovertemplate:'Log(K/F) %{x:.3f}<br>%{y} days<br>Volatility %{z:.2f}%<extra></extra>'};
  }
  Plotly.react(target,traces,{
    paper_bgcolor:'#102339',plot_bgcolor:'#102339',font:{family:'Inter, Segoe UI, sans-serif',size:13,color:'#dbe8f3'},
    margin:{l:0,r:0,b:50,t:20},
    scene:{
      aspectmode:'manual',aspectratio:{x:1.5,y:1.25,z:.85},
      camera:{eye:{x:1.55,y:-1.72,z:1.48}},
      xaxis:{title:{text:'Log(K/F)'},backgroundcolor:'#102339'},
      yaxis:{title:{text:'Days to expiry'},backgroundcolor:'#102339'},
      zaxis:{...(zValues.length&&zMax-zMin<.01?{range:[zMin-.5,zMax+.5]}:{}),tickformat:'.2f',title:{text:'Volatility (%)'},backgroundcolor:'#102339'}
    },
    legend:{orientation:'h',x:0,y:1},uirevision:volLab.ticker+String(full)
  },{responsive:true,displaylogo:false,displayModeBar:false});
}

function renderVolSmile(){
  const data=volLab.smile;if(!data)return;
  $('volContent').innerHTML=plotContainer('Smile & skew','Observed markers · model curve')+
    table('Smile metrics',['Days','ATM IV','Forward','ATM skew','ATM curvature'],(data.metrics||[]).map(x=>[x.days+'d',percent(x.atm_iv,2),stock(x.forward),fmt(x.atm_skew,6),fmt(x.atm_curvature,6)]));
  const fit=data.metrics?.[0]?.fit;
  if(fit){
    $('volContent').insertAdjacentHTML('beforeend',metrics([
      ['Standalone RMSE',fmt(fit.standalone_rmse,2)+' pts','Before calendar constraints'],
      ['Surface RMSE',fmt(fit.surface_rmse,2)+' pts',fit.calendar_refit?'Calendar refit applied':'No calendar refit'],
      ['Mean error',fmt(fit.mean_error,2)+' pts','Fitted minus observed IV'],
      ['Max absolute error',fmt(fit.max_error,2)+' pts',fit.quotes+' quotes · volatility points']
    ]));
    const gap=fit.largest_pre_refit_conflict;
    if(gap){
      const note=document.createElement('p');
      note.className='note';
      note.textContent='Largest calendar conflict before refitting occurred against the '+gap.prior_days+
        '-day fit at log(K/F) = '+fmt(gap.log_moneyness,4)+
        '. Earlier total variance exceeded the standalone fit by '+fmt(gap.variance_gap,8)+'.';
      $('volContent').append(note);
    }
  }
  drawMultiLine('Smile & skew',data.traces||[],percent);
}
function drawMultiLine(title,traces,formatter){
  const target=$(plotId(title));if(!target)return;
  const ivs=traces.flatMap(t=>t.y).filter(Number.isFinite).map(v=>v*100);
  const low=Math.min(...ivs),high=Math.max(...ivs);
  const scale=ivs.length&&high-low<.5?{range:[low-.5,high+.5]}:{};
  Plotly.react(target,traces.map((trace,index)=>({
    name:trace.name,x:trace.x,y:trace.y.map(value=>value==null?null:value*100),
    mode:trace.mode||'lines',
    line:{color:index%2?'#56e6c4':'#a98be8',width:2.5},
    marker:{color:trace.model==='observed'?'#d6dde4':'#56e6c4',size:6}
  })),{
    paper_bgcolor:'#102339',plot_bgcolor:'#102339',font:{family:'Inter, Segoe UI, sans-serif',size:13,color:'#dbe8f3'},
    xaxis:{title:{text:'Log-forward moneyness'}},yaxis:{...scale,title:{text:'Implied volatility (%)'},tickformat:'.2f',ticksuffix:'%'},
    margin:{l:96,r:28,t:30,b:78},legend:{orientation:'h'}
  },{responsive:true,displaylogo:false});
}

function renderVolTerm(){
  const data=volLab.term;if(!data)return;
  $('volContent').innerHTML=plotContainer('Implied volatility term structure','ATM / selected log-forward moneyness')+
    table('Total variance and support',['Days','IV','Total variance'],(data.days||[]).map((day,i)=>[day+'d',percent(data.volatilities[i],2),fmt(data.total_variance[i],8)]))+
    '<details><summary>Forward-volatility matrix</summary><div id="forwardMatrix" class="scroll"></div></details>';
  drawTerm(data);
  drawMatrix(data);
}
function drawTerm(data){
  const trace=(data.traces||[])[0];if(!trace)return;
  $('volContent').insertAdjacentHTML('beforeend','');
  linePlot('Implied volatility term structure',trace.x,trace.y,x=>percent(x,2));
}
function drawMatrix(data){
  const matrix=data.forward_volatility_matrix||[],days=data.days||[];
  $('forwardMatrix').innerHTML='<table><tr><th>Start / End</th>'+days.map(x=>'<th>'+fmt(x,0)+'d</th>').join('')+'</tr>'+
    matrix.map((row,i)=>'<tr><th>'+fmt(days[i],0)+'d</th>'+row.map(value=>'<td>'+ (value===null||Number.isNaN(value)?'—':percent(value,2))+'</td>').join('')+'</tr>').join('')+'</table>';
}

function renderVolCalibration(){
  const data=volLab.calibration;if(!data)return;
  $('volContent').innerHTML=metrics([
    ['Calibration model',String(data.model).toUpperCase(),'isolated clone'],['Runtime',fmt(data.runtime_ms||0,2)+' ms','actual Python runtime'],
    ['Status',data.status||'Unavailable','calibration'],['Quotes',fmt((data.observed||[]).length,0),'accepted']
  ])+table('Calibration parameters',['Days / Parameter','Values'],(data.parameters||[]).map(row=>[row.days||'Heston',escapeHtml(JSON.stringify(row))]))+
    table('Calibration errors',['Metric','Value'],Object.entries(data.metrics||{}).map(([key,value])=>[key,formatGeneric(value)]))+
    '<details open><summary>Model playground</summary><small>Scenario parameters are evaluated on an isolated clone and never mutate the production surface.</small>'+
    '<div id="playgroundFields"></div><button class="secondary" id="runPlayground">Apply scenario</button><div id="playgroundResult"></div></details>';
  renderPlaygroundFields(data);
  $('runPlayground')?.addEventListener('click',runVolPlayground);
}

function renderPlaygroundFields(data){
  const target=$('playgroundFields');
  const model=String(data.model||volLab.model).toLowerCase();
  if(model==='heston'){
    const parameters=data.parameters||{};
    target.innerHTML=['v0','kappa','theta','xi','rho'].map(name=>'<label>'+name+
      '<input data-playground="'+name+'" type="number" step="any" value="'+(parameters[name]??0)+'"></label>').join('');
  }else{
    const row=(data.parameters||[])[0]||{};
    target.innerHTML=['a','b','rho','m','sigma'].map(name=>'<label>'+name+
      '<input data-playground="'+name+'" type="number" step="any" value="'+(row[name]??0)+'"></label>').join('')+
      '<label>Maturity<input data-playground="days" type="number" value="'+(row.days||volLab.days||30)+'"></label>';
  }
}
async function runVolPlayground(){
  const parameters={};
  document.querySelectorAll('[data-playground]').forEach(el=>parameters[el.dataset.playground]=+el.value);
  const response=await fetch('/api/volatility/playground?ticker='+encodeURIComponent(volLab.ticker),{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({model:volLab.model,parameters,points_per_smile:41})
  });
  const result=await response.json();
  $('playgroundResult').innerHTML=response.ok?
    '<small class="note">Scenario evaluated without mutating production calibration. Runtime '+fmt(result.runtime_ms||0,2)+' ms.</small>':
    '<div class="error">'+escapeHtml(result.detail)+'</div>';
}

function renderVolDiagnostics(){
  const data=volLab.diagnostics;if(!data)return;
  $('volContent').innerHTML=table('Quote cleaning funnel',['Stage','Count'],(data.funnel||[]).map(row=>[row.stage,fmt(row.count,0)]))+
    metrics([['Calendar violations',fmt(data.arbitrage?.calendar_violations||0,0),'tested grid'],['Butterfly violations',fmt(data.arbitrage?.butterfly_violations||0,0),'tested grid']])+
    table('Rejected observations',['Contract','Strike','Bid','Ask','Reason'],(data.rejected_quotes||[]).slice(0,200).map(row=>[row.contract_symbol,stock(row.strike),row.bid, row.ask,row.reason]))+
    '<section><div class="row"><div><h2>Independent Model Validation</h2><small>IV, interpolation, SVI, Dupire and Heston reference controls.</small></div>'+
    '<button class="primary" id="runVolIndependentValidation">Run Independent Validation</button></div>'+
    '<div id="volIndependentValidation"></div></section>';
  $('runVolIndependentValidation').onclick=runVolIndependentValidation;
}

async function runVolIndependentValidation(){
  const button=$('runVolIndependentValidation'),target=$('volIndependentValidation');
  button.disabled=true;button.textContent='Validating…';target.textContent='Running fast deterministic volatility validation…';
  try{
    const response=await fetch('/api/validation/run',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({
        scopes:['volatility'],fast_only:true,
        ticket:{ticker:volLab.ticker,model:volLab.model}
      })
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail);
    renderIndependentValidation(data,target);
  }catch(error){
    target.innerHTML='<div class="error">'+escapeHtml(error.message)+'</div>';
  }finally{
    button.disabled=false;button.textContent='Run Independent Validation';
  }
}
function renderVolResearch(){
  const data=volLab.research;if(!data)return;
  $('volContent').innerHTML=plotContainer('Volatility cone','Rolling realized volatility percentiles')+
    table('Realized volatility',['Window','Current'],Object.entries(data.realized_volatility||{}).map(([days,value])=>[days+' trading days',value==null?'—':percent(value,2)]))+
    table('Research statistics',['Metric','Value'],[['Volatility of volatility',data.volatility_of_volatility==null?'—':percent(data.volatility_of_volatility,2)],['Return / RV-change correlation',data.return_rv_correlation==null?'—':fmt(data.return_rv_correlation,4)]])+
    '<div class="warn-small">Insufficient historical IV observations unless snapshots have been archived.</div>';
  const labels=(data.cone||[]).map((_,i)=>[10,20,30,60,90][i]);
  drawCone(data.cone||[],labels);
}
function drawCone(rows,labels){
  const target=$('plot-volatility-cone');if(!target)return;
  const values=rows.flat(),lo=Math.min(...values),hi=Math.max(...values);
  const W=target.clientWidth||900,H=300,L=60,U=20,B=H-28;
  const X=i=>L+(W-L-18)*i/(rows.length-1||1),Y=v=>U+(B-U)*(hi-v)/(hi-lo||1);
  let svg='<svg role="img" viewBox="0 0 '+W+' '+H+'">';
  for(let q=0;q<rows[0]?.length;q++){svg+='<path d="M'+rows.map((r,i)=>X(i)+','+Y(r[q])).join(' L')+'" fill="none" stroke="'+(q===2?'#56e6c4':'#a98be8')+'" stroke-width="2"/>'}
  target.innerHTML=svg+'</svg>';
}

function refreshVolLab(refresh=true){const symbol=$('volTicker')?.value.trim().toUpperCase()||volLab.ticker;resetVolTicker(symbol);loadVolatilityTab(refresh)}
function recalibrateVolLab(){volLab.calibration=null;refreshVolLab(true)}
function fullscreenVolLab(){document.documentElement.requestFullscreen?.()}
async function exportVolatilityCsv(){
  const response=await fetch('/api/volatility/export?ticker='+encodeURIComponent(volLab.ticker)+'&format=csv');
  if(!response.ok)throw new Error(await response.text());
  const blob=await response.blob();
  const a=document.createElement('a');
  a.download='FoMo-'+volLab.ticker+'-volatility.csv';
  a.href=URL.createObjectURL(blob);
  a.click();
  URL.revokeObjectURL(a.href);
}
