const state={tab:-1};
const pages={'-1':'Home',0:'Equity derivatives',1:'Volatility',4:'P&L attribution'};
const kinds={european:'European option',american:'American option',digital:'Cash digital',barrier:'Down-and-out',basket:'Basket option',autocallable:'Autocallable',variance:'Variance swap'};
let serial=0,kind='european',volTab=1,expiry=90;
const cache=new Map();
const controls=$('controls'),results=$('results');
function options(list,val){
  return Object.entries(list).map(([k,label])=>'<option value="'+k+'" '+(k==val?'selected':'')+'>'+escapeHtml(label)+'</option>').join('');
}
async function data(path){
  if(cache.has(path))return cache.get(path);
  const response=await fetch(path);
  if(!response.ok)throw Error('Unable to load example. Refresh to try again.');
  const rows=await response.json();
  cache.set(path,rows);
  return rows;
}
function fail(err){results.innerHTML='<section class="error">'+escapeHtml(err.message)+'</section>'}
function clearPlot(){
  for(const el of document.querySelectorAll('.js-plotly-plot'))Plotly.purge(el);
  results.replaceChildren();
}
async function render(){
  const id=++serial;
  clearPlot();
  controls.replaceChildren();
  $('welcome').hidden=state.tab!==-1;
  $('desk').hidden=state.tab===-1;
  $('page').textContent=pages[state.tab];
  $('nav').innerHTML=[-1,0,1,4].map(i=>'<button class="'+(state.tab===i?'on':'')+'" onclick="state.tab='+i+';render()">'+pages[i]+'</button>').join('');
  try{
    if(state.tab===0)return ticket();
    if(state.tab===1){
      const rows=await data('surface.json');
      if(id===serial)drawVol(rows);
    }
    if(state.tab===4){
      const runs=await data('cases.json');
      if(id!==serial)return;
      controls.innerHTML='<section class="inputs"><label>Portfolio scenario<select id="scenario" data-field="pnlCase">'+runs.map((r,i)=>'<option value="'+r.case_id+'">'+(i+1)+'. '+escapeHtml(r.case_name)+'</option>').join('')+'</select></label></section>';
      const change=()=>{pnlLab.caseId=+$('scenario').value;pnlLab.result=runs.find(r=>r.case_id===pnlLab.caseId);renderPnlWorkspace()};
      $('scenario').value=pnlLab.caseId;
      $('scenario').onchange=change;
      change();
    }
  }catch(e){if(id===serial)fail(e)}
}
function renderPnlWorkspace(){
  clearPlot();
  const r=pnlLab.result;
  results.innerHTML=attributionTabs(r)+(pnlLab.tab?methodSummary(r):dailySummary(r));
  drawPnlChart();
}
const help={
  spot:'Current stock price in USD, e.g. 100.',
  strike:'Exercise price in USD, e.g. 105.',
  days:'Calendar days remaining, e.g. 90.',
  vol:'Annualized implied volatility in percent. Enter 25 for 25%.',
  rate:'Continuously compounded annual rate. Enter 4 for 4%.',
  barrier:'Continuous knock-out level below spot. Try 90 when spot is 100.',
  corr:'Return correlation between the two stocks. Try 0.5.',
  fixed:'Contract volatility strike. Enter 25 for 25%.',
  coupon:'Coupon per observation. Enter 2 for 2% of principal.'
};
function num(name,label,value,min,max,step='any'){
  return `<label>${label}<input data-help="${help[name]}" required type="number" name="${name}" min="${min}" max="${max}" step="${step}" value="${value}"></label>`;
}
function ticket(){
  const multi=['basket','autocallable'].includes(kind),swap=kind==='variance',note=kind==='autocallable';
  let html='<label>Product<select name="kind" id="kind" data-help="Choose a contract, e.g. European option.">'+options(kinds,kind)+'</select></label>';
  if(!swap)html+=num('spot',multi?'Stock A ($)':'Spot ($)',100,20,500);
  if(!swap&&!note)html+='<label>Side<select name="side" data-help="A call benefits from a rise. A put benefits from a fall."><option value="call">Call</option><option value="put" '+(kind==='american'?'selected':'')+'>Put</option></select></label>'+num('strike','Strike ($)',100,20,500)+num('days','Days to expiry',90,7,730,1);
  html+=num('vol',multi?'Stock A IV (%)':'Volatility (%)',multi?20:swap?30:25,5,80)+num('rate','Rate (%)',4,0,12);
  if(kind==='barrier')html+=num('barrier','Barrier ($)',90,1,499);
  if(multi)html+=num('corr','Correlation',.5,-.95,.95);
  if(note)html+=num('coupon','Coupon (%)',2,0,10);
  if(swap)html+=num('fixed','Strike vol (%)',25,5,80);
  controls.innerHTML='<section><form id="ticket" class="inputs">'+html+'<button class="primary" type="submit">Reprice</button></form></section>';
  $('kind').onchange=()=>{kind=$('kind').value;ticket()};
  $('ticket').onsubmit=e=>{e.preventDefault();priceTicket()};
  priceTicket();
}
function chartBox(title,note){
  return '<section class="night"><h2>'+title+'</h2><div id="plot"></div><small>'+note+'</small></section>';
}
function plot(series,x,y,layout={}){
  const base=riskPlotLayout();
  return Plotly.newPlot('plot',series,{...base,margin:{l:65,r:20,t:15,b:62},
    xaxis:{...base.xaxis,title:{text:x}},yaxis:{...base.yaxis,title:{text:y}},
    legend:{orientation:'h',x:0,y:1.12},...layout},riskPlotOptions());
}
function trace(x,y,name,mode='lines',color='#58e2bf'){
  return {x,y,name,mode,marker:{color,size:7},line:{color,width:2}};
}
async function priceTicket(){
  const id=++serial;
  clearPlot();results.textContent='Pricing…';
  const params=new URLSearchParams(new FormData($('ticket')));
  try{
    const response=await fetch('/price?'+params),p=await response.json();
    if(id!==serial)return;
    if(!response.ok)throw Error(typeof p.detail==='string'?p.detail:'Check the input ranges.');
    const note=kind==='autocallable',swap=kind==='variance',basket=kind==='basket';
    const info={european:'European exercise. The smooth curve holds volatility and time to expiry fixed.',american:'Early exercise allowed. The chart shows the payoff if held to expiry.',barrier:'Continuous monitoring. The curve assumes no earlier breach. A barrier touch cancels the option.',digital:'Pays $1 if the option ends strictly in the money.',basket:'Equal weights. Stock B is $100 with 30% IV. 20,000 paths with a geometric control.',autocallable:'$1,000 note. Initial fixings $100 each. Stock B is $100 with 30% IV. Worst-of memory coupons at 80%, call at 100%, maturity protection at 60%. 20,000 paths.',variance:'One year, 252 observations. Settlement uses realized variance. Fair value uses a synthetic flat volatility strip.'};
    results.innerHTML=metrics([['Fair value',premium(p.price),p.model,'green'],...Object.entries(p.stats).map(([k,v])=>[k,fmt(v,4),''])])+chartBox(note?'Redemption probability':swap?'Settlement at maturity':'Payoff at expiry',info[kind]+' Zero dividends. Values exclude premiums.');
    if(p.tree!=null){
      results.innerHTML+=table('Numerical check',['Method','Price per share','Gap to formula'],
        [['Black–Scholes–Merton',premium(p.price),'—'],['Binomial · 1,000 steps',premium(p.tree),usd(p.tree-p.price,6)]],
        'Both methods use the same inputs. Agreement checks the calculation. An independent market comparison requires a separate quote.');
    }
    const payoff=trace(p.x,p.y,'Expiry','lines','#ffbd7a');
    if(kind==='digital'){
      const strike=+params.get('strike');
      if(strike>p.x[0] && strike<p.x.at(-1)){
        payoff.x=[p.x[0],strike,strike,p.x.at(-1)];
        payoff.y=[p.y[0],p.y[0],p.y.at(-1),p.y.at(-1)];
      }
    }
    await plot(note?[{type:'bar',x:p.x,y:p.y,marker:{color:'#50d9b6'}}]:[...(p.curve?[trace(p.x,p.curve,'Today')]:[]),payoff],note?'Observation':swap?'Realized volatility (%)':basket?'Basket value ($)':'Stock price ($)',note?'Probability (%)':'Value ($)');
  }catch(e){if(id===serial)fail(e)}
}
function drawVol(rows){
  clearPlot();
  const days=[...new Set(rows.map(q=>q.days))],slice=d=>rows.filter(q=>q.days===d);
  controls.innerHTML='<nav>'+['Market overview','Smile & skew','Term structure','Volatility surface'].map((v,i)=>'<button class="'+(i===volTab?'on':'')+'" data-vol="'+i+'">'+v+'</button>').join('')+'</nav>'+
    (volTab<=1?'<section class="inputs"><label>Expiry<select id="expiry" data-help="Choose a synthetic expiry, e.g. 90 days.">'+days.map(d=>'<option '+(expiry===d?'selected':'')+' value="'+d+'">'+d+' days</option>').join('')+'</select></label></section>':'');
  controls.querySelectorAll('button').forEach(b=>b.onclick=()=>{volTab=+b.dataset.vol;drawVol(rows)});
  if($('expiry'))$('expiry').onchange=()=>{expiry=+$('expiry').value;drawVol(rows)};
  const q=slice(expiry),atm=days.map(d=>slice(d).find(r=>r.log_moneyness===0)),held=rows.filter(r=>r.held_out);
  results.innerHTML=metrics([['Spot','$100','Synthetic stock'],['Expiries',days.length,'30–180 days'],['Fitted quotes',rows.length-held.length,'SVI'],['Held-out RMSE',fmt(Math.sqrt(held.reduce((a,b)=>a+b.error_pts**2,0)/held.length),4),'Vol points · 60 quotes']]);
  if(volTab===0){
    results.innerHTML+=table('Option chain · '+expiry+' days',['Strike','Observed IV','SVI','Sample'],q.map(r=>[usd(r.strike),percent(r.iv_mid),percent(r.fit),r.held_out?'Held out':'Fit']),'Synthetic quotes · 3% rate · zero dividends');
    return;
  }
  const term=volTab===2,surface=volTab===3,points=term?atm:q;
  results.innerHTML+=chartBox(surface?'SVI volatility surface':term?'At-the-money term structure':'Smile & skew · '+expiry+' days','Synthetic quotes · 3% rate · zero dividends. Alternate strikes were withheld from calibration.');
  if(surface){
    const axis=text=>({title:{text},gridcolor:'#486377'});
    plot([{type:'surface',colorscale:'Viridis',x:q.map(r=>r.log_moneyness),y:days,z:days.map(d=>slice(d).map(r=>100*r.fit)),colorbar:{title:{text:'IV %'}}}],'','',{scene:{xaxis:axis('Log(K/F)'),yaxis:axis('Days'),zaxis:axis('IV %')},margin:{t:0,b:10,l:5,r:5}});
  }else{
    const x=points.map(r=>term?r.days:r.log_moneyness);
    plot([trace(x,points.map(r=>100*r.fit),'SVI'),trace(x,points.map(r=>100*r.iv_mid),'Observed','markers','#ffbd7a')],term?'Days to expiry':'Log(K/F)','Implied volatility (%)');
  }
}
render();
