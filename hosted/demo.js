const state={tab:-1};
const pages={'-1':'Home',0:'Equity derivatives',1:'Volatility',4:'P&L attribution'};
const kinds={european:'European option',american:'American option',asian:'Asian option',lookback:'Lookback option',digital:'Cash digital',barrier:'Down-and-out',basket:'Basket option',autocallable:'Autocallable',variance:'Variance swap'};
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
async function render(force=false){
  const id=++serial;
  clearPlot();
  controls.replaceChildren();
  $('welcome').hidden=state.tab!==-1;
  $('desk').hidden=state.tab===-1;
  $('page').textContent=pages[state.tab];
  $('nav').innerHTML=[-1,0,1,4].map(i=>'<button class="'+(state.tab===i?'on':'')+'" onclick="state.tab='+i+';render()">'+pages[i]+'</button>').join('');
  $('source').replaceChildren();
  $('label').textContent=state.tab===4||!marketMode?'Synthetic demo / USD':'End-of-day snapshot / USD';
  try{
    if($('batchPlot'))Plotly.purge('batchPlot');
    $('comparison').dataset.generation=String(id);$('comparison').replaceChildren();
    if(state.tab===0)$('comparison').textContent='Loading dated comparison…';
    if(state.tab===0||state.tab===1)return await startDesk(id,force);
    if(state.tab===4){
      const runs=await data('cases.json');
      if(id!==serial)return;
      controls.innerHTML='<section class="inputs"><label>Portfolio scenario<select id="scenario" data-field="pnlCase">'+runs.map((r,i)=>'<option value="'+r.case_id+'">'+(i+1)+'. '+escapeHtml(r.case_name)+'</option>').join('')+'</select></label></section>';
      const change=()=>{pnlLab.caseId=+$('scenario').value;pnlLab.result=runs.find(r=>r.case_id===pnlLab.caseId);renderPnlWorkspace()};
      $('scenario').value=pnlLab.caseId;
      $('scenario').onchange=change;
      change();
    }
  }catch(e){if(id===serial){if($("status"))$("status").textContent="Market data unavailable. No demo values substituted.";fail(e);
    if(state.tab===0)showSession(kind,{},'',true);
    if(twin()&&state.tab===0){
      controls.innerHTML='<button id="singleStock">Return to European option</button>';
      $('singleStock').onclick=()=>{kind='european';render()};
    }
  }}
}
function renderPnlWorkspace(){
  clearPlot();
  const r=pnlLab.result;
  results.innerHTML=attributionTabs(r)+(pnlLab.tab?methodSummary(r):dailySummary(r));
  drawPnlChart();
}
const help={
  dividend:'Annual dividend yield in percent.',
  dividend_b:'Second stock annual dividend yield in percent.',
  spot_b:'Second stock price in USD.',
  vol_b:'Second stock annual volatility in percent.',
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
let marketMode=true,symbol='AMZN',second='MSFT',book=null,other=null;
const nearest=(xs,dist)=>xs.reduce((a,b)=>!a||dist(b)<dist(a)?b:a,null);
const rounded=x=>x==null?'':+x.toFixed(5);
const twin=()=>kind==='basket'||kind==='autocallable';
function showSource(){
  const two=state.tab===0&&twin();
  $('source').innerHTML='<section><form class="inputs" id="search"><datalist id="names"><option>AMZN</option><option>NVDA</option><option>AAPL</option><option>MSFT</option><option>META</option><option>TSLA</option><option>SPY</option></datalist>'+
    '<label>Ticker<input list="names" id="ticker" data-help="AMZN, NVDA, AAPL, MSFT, META, TSLA or SPY" maxlength="8" required></label>'+
    (two?'<label>Second ticker<input list="names" id="tickerB" data-help="Second stock, e.g. MSFT" maxlength="8" required></label>':'')+
    '<button type="submit" class="primary">Load snapshot</button><button type="button" id="demoMode">Use demo</button></form><p id="status" role="status"></p></section>';
  $('ticker').value=symbol;
  if(two)$('tickerB').value=second;
  $('demoMode').onclick=()=>{marketMode=false;render()};
  $('search').oninput=()=>{
    ++serial;
    clearPlot();
    controls.replaceChildren();
    $('status').textContent='Select Load snapshot to load the dated quotes.';
  };
  $('search').onsubmit=e=>{
    e.preventDefault();
    symbol=$('ticker').value.trim().toUpperCase();
    if(two)second=$('tickerB').value.trim().toUpperCase();
    marketMode=true;render(true);
  };
}
async function snapshot(ticker,force,id){
  if(!/^[A-Z]{1,6}(-[A-Z])?$/.test(ticker))throw Error('Enter a US symbol such as NVDA.');
  const url='/market/'+ticker;
  const prev=cache.get(url);
  if(!force&&prev&&Date.now()-prev.saved<120000)return prev.value;
  for(let i=0;i<150;i++){
    if(id!==serial)return;
    const res=await fetch(url+(force&&!i?'?refresh=true':''),{cache:'no-store'});
    if(res.status===202){await new Promise(done=>setTimeout(done,1200));continue}
    if(!res.headers.get('content-type')?.includes('application/json'))throw Error('Market server unavailable. Retry shortly.');
    const value=await res.json();
    if(!res.ok)throw Error(ticker+' · '+value.detail);
    cache.set(url,{saved:Date.now(),value});
    return value;
  }
  throw Error('Market request timed out. Retry to check the feed.');
}
function describe(m){
  return m.symbol+' · '+usd(m.spot)+' · Close '+m.asof+' · DoltHub · US Treasury '+m.curve_date+' · '+m.warnings.join(' ');
}
async function startDesk(id,force){
  showSource();
  book=other=null;
  if(marketMode){
    $('status').textContent='Loading '+symbol+' spot, Treasury curve and listed options…';
    const two=state.tab===0&&twin();
    if(two&&symbol===second)throw Error('Choose two different stocks.');
    const loaded=await Promise.all([snapshot(symbol,force,id),two?snapshot(second,force,id):null]);
    if(id!==serial)return;
    [book,other]=loaded;
    if(other&&book.asof!==other.asof)throw Error('Snapshot dates differ. Reload both stocks.');
    $('status').textContent=loaded.filter(Boolean).map(describe).join(' | ');
  }else $('status').textContent='Demo mode · Synthetic data only. Select Load snapshot to return to quotes.';
  if(state.tab===0){
    if(book)showSession(kind,book.comparisons,book.asof,book.refresh_failed);
    else fetch('/api/comparisons',{cache:'no-store'}).then(x=>x.json()).then(x=>{
      if(state.tab===0&&!marketMode&&$('comparison').dataset.generation===String(id))
        showSession(kind,x.rows,x.date,x.refresh_failed);
    }).catch(()=>{if($('comparison').dataset.generation===String(id))showSession(kind,{},'',true)});
    $('comparison').dataset.generation=String(id);
    return ticket();
  }
  const rows=marketMode?book.rows:await data('surface.json');
  if(id!==serial)return;
  if(!rows.length)throw Error('No usable options for this ticker. A surface cannot be shown.');
  if(!rows.some(x=>x.days===expiry))expiry=nearest(rows,x=>Math.abs(x.days-30)).days;
  drawVol(rows);
}
function choose(m,days,strike){
  if(!m)return null;
  const date=nearest(m.rows,x=>Math.abs(x.days-days));
  if(!date||Math.abs(date.days-days)>Math.max(10,days*.25))return null;
  const q=nearest(m.rows.filter(x=>x.days===date.days),x=>Math.abs(x.strike-strike));
  return q&&Math.abs(q.strike/strike-1)<.1?q:null;
}
// Use observed option mids, avoiding SVI parameters fitted to the target.
// Ticket estimates are separate from the strictly held-out references.
function surfacePoint(m,days,k,holdout=false){
  if(!m||!Number.isFinite(days)||!(k>0))return null;
  const dates=new Map();
  for(const x of m.rows){
    if(x.basis!=='Mid'||!(x.iv_mid>0)||!(x.ask>=x.bid&&x.bid>0))continue;
    if(holdout&&x.days===days&&x.strike===k)continue;
    if(!dates.has(x.days))dates.set(x.days,[]);
    dates.get(x.days).push(x);
  }
  const knots=[];
  for(const [d,rows] of dates){
    rows.sort((a,b)=>a.strike-b.strike);
    const a=rows.filter(x=>x.strike<=k).at(-1),b=rows.find(x=>x.strike>=k);
    if(!a||!b)continue;
    const w=a===b?0:Math.log(k/a.strike)/Math.log(b.strike/a.strike);
    const label=a.expiry+' · '+usd(a.strike)+(a===b?'':' / '+usd(b.strike));
    knots.push({days:d,iv_mid:a.iv_mid+w*(b.iv_mid-a.iv_mid),label});
  }
  knots.sort((a,b)=>a.days-b.days);
  const l=knots.filter(x=>x.days<=days).at(-1),u=knots.find(x=>x.days>=days);
  if(!l||!u){
    if(!(kind==="autocallable"||kind==="variance")||!l||u||days!==365)return null;
    return {...l,label:l.label+' · flat IV extension to 365 days (scenario only)'};
  }
  if(l===u)return l;
  const closed=new Set(['2026-12-25','2027-01-01','2027-01-18','2027-02-15','2027-03-26','2027-05-31','2027-06-18','2027-07-05','2027-09-06','2027-11-25','2027-12-24']);
  let elapsed=0,total=0;
  for(let i=l.days+1;i<=u.days;i++){
    const dt=new Date(Date.parse(m.asof+'T00:00:00Z')+86400000*i);
    if(dt.getUTCDay()%6&&!closed.has(dt.toISOString().slice(0,10))){total++;if(i<=days)elapsed++}
  }
  const a=l.days*l.iv_mid**2,b=u.days*u.iv_mid**2;
  if(!total||b<a)return null;
  return {iv_mid:Math.sqrt((a+(b-a)*elapsed/total)/days),label:l.label+' to '+u.label+' · session-weighted variance'};
}

function ticket(){
  const multi=twin(),swap=kind==='variance',note=kind==='autocallable';
  const s=book?.spot??100,s2=other?.spot??100;
  const ref=book?nearest(book.rows,x=>Math.abs(x.days-30)):null;
  const days=note||swap?365:book?(ref?.days??30):90;
  const row=choose(book,days,s);
  const strike=multi?(s+s2)/2:row?.strike??s;
  const held=kind==='american'||kind==='european';
  const initialA=surfacePoint(book,days,multi?s:strike,held), initialB=surfacePoint(other,days,s2);
  const iv=x=>x?rounded(100*x.iv_mid):'';
  const rate=book?book.rates[days]:.04;
  let html='<label>Product<select name="kind" id="kind" data-help="Select an equity product.">'+options(kinds,kind)+'</select></label>';
  if(!swap||book)html+=num('spot',multi?'Stock A ($)':'Spot ($)',s,.01,100000);
  if(!swap&&!note)html+='<label>Side<select name="side" data-help="Call or put"><option value="call">Call</option><option value="put" '+(kind==='american'&&(!row||row.option_type==='put')?'selected':'')+'>Put</option></select></label>'+num('strike','Strike ($)',rounded(strike),.01,100000)+num('days','Days to expiry',days,7,730,1);
  html+=num('vol',multi?'Stock A IV (%)':'Volatility (%)',book?iv(initialA):multi?20:swap?30:25,2,200)+num('rate','Rate (%)',rate==null?'':rounded(rate*100),0,12);
  if(book)html+=num('dividend','Dividend (%)',rounded(100*book.dividend),0,50);
  if(kind==='barrier')html+=num('barrier','Barrier ($)',rounded(s*.9),.001,100000);
  if(multi){
    if(other)html+=num('spot_b','Stock B ($)',s2,.01,100000)+num('vol_b','Stock B IV (%)',iv(initialB),2,200)+num('dividend_b','B dividend (%)',rounded(other.dividend*100),0,50);
    html+=num('corr','Assumed correlation',.5,-.95,.95);
  }
  if(note)html+=num('coupon','Coupon (%)',2,0,10);
  if(swap)html+=num('fixed','Contract strike vol (%)',25,2,200);
  controls.innerHTML='<section><form id="ticket" class="inputs">'+html+'<button class="primary" type="submit">Reprice</button></form><small id="basis"></small></section>';
  const form=$('ticket'),fields=form.elements;
  $('kind').onchange=()=>{kind=$('kind').value;render()};
  form.onsubmit=e=>{e.preventDefault();priceTicket()};
  function source(m,x){
    return m.symbol+' · '+(x?x.label+' · observed smile'+(held?' · exact target excluded':''):'No bracketing quotes. Enter volatility manually.');
  }
  function update(a,b){
    $('basis').textContent=book?source(book,a)+(other?' | '+source(other,b):'')+' · Rates use a Treasury yield proxy. Editable inputs are assumptions.':'Synthetic example';
  }
  update(initialA,initialB);
  form.oninput=e=>{
    if(e.target.name==='kind')return;
    ++serial;clearPlot();
    results.textContent='Inputs changed. Select Reprice to update.';
    if(!book)return;
    if(['days','strike'].includes(e.target.name)){
      const d=+fields.days.value,k=+fields.strike.value;
      const a=surfacePoint(book,d,multi?s:k,held),b=surfacePoint(other,d,s2);
      fields.vol.value=iv(a);
      if(other)fields.vol_b.value=iv(b);
      const tenor=nearest(Object.keys(book.rates),t=>Math.abs(+t-d));
      fields.rate.value=tenor?rounded(100*book.rates[tenor]):'';
      update(a,b);
    }else $('basis').textContent='Edited scenario · Review all inputs before repricing. Volatility and rate stay fixed unless the strike or tenor changes.';
  };
  if(form.checkValidity())priceTicket();
  else results.innerHTML='<section><h2>Your ticket</h2><p>Market inputs incomplete. Enter missing inputs and reprice to compare a broker quote.</p><small>'+escapeHtml(quoteRequirements[kind])+'</small></section>';
}
function chartBox(title,note){
  return '<section class="night"><h2>'+title+'</h2><div id="plot"></div><small>'+note+'</small></section>';
}
function plot(series,x,y,layout={},plotId='plot'){
  const base=riskPlotLayout();
  return Plotly.newPlot(plotId,series,{...base,margin:{l:65,r:20,t:15,b:62},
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
    const info={asian:'Arithmetic mean of the last five calendar days including expiry. The reference warrant below uses its own exchange fixing calendar.',lookback:'Fixed strike with continuous monitoring from today. The horizontal axis shows the running extreme.',european:'European exercise. The smooth curve holds volatility and time to expiry fixed.',american:'Early exercise allowed. The chart shows the payoff if held to expiry.',barrier:'Continuous monitoring. The curve assumes no earlier breach. A barrier touch cancels the option.',digital:'Pays $1 if the option ends strictly in the money.',basket:'Equal weights. Stock B is $100 with 30% IV. 20,000 paths with a geometric control.',autocallable:'$1,000 note. Initial fixings $100 each. Stock B is $100 with 30% IV. Worst-of memory coupons at 80%, call at 100%, maturity protection at 60%. 20,000 paths.',variance:'One year, 252 observations. Settlement uses realized variance. Fair value uses a synthetic flat volatility strip.'};
    results.innerHTML=metrics([['Fair value',premium(p.price),p.model,'green'],...Object.entries(p.stats).map(([k,v])=>[k,fmt(v,4),''])])+chartBox(note?'Redemption probability':swap?'Settlement at maturity':'Payoff at expiry',(book?info[kind].replace('Stock B is $100 with 30% IV. ','').replace('Initial fixings $100 each.','Initial fixings equal the two input spots.').replace('a synthetic flat volatility strip','a flat strip at the selected volatility'):info[kind]+' Zero dividends.')+' Values exclude premiums.');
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
    await plot(note?[{type:'bar',x:p.x,y:p.y,marker:{color:'#50d9b6'}}]:[...(p.curve?[trace(p.x,p.curve,'Today')]:[]),payoff],note?'Observation':swap?'Realized volatility (%)':basket?'Basket value ($)':kind==='asian'?'Average price ($)':kind==='lookback'?'Running extreme ($)':'Stock price ($)',note?'Probability (%)':'Value ($)');
    if(id===serial)ticketQuote(params,p.price);
  }catch(e){if(id===serial)fail(e)}
}
function priorityReview(book){
  const rows=(book.priority_history||[]).filter(r=>r.before&&r.after);
  if(!rows.length)return '';
  const lines=rows.slice().reverse().map(r=>{
    const x=r.after,b=r.before;
    const method=book.symbol==='SPY'?(r.local?'American · spline':'American · SVI'):
      r.uncertain?'Uncertain date · SVI':r.estimated_dates.length?'Event scenario':'SVI';
    return [escapeHtml(r.asof),escapeHtml(r.expiry),method,Number(x.priced)+' / '+Number(r.eligible),
      Number(b.inside)+' → '+Number(x.inside),Number(x.under5)+' / '+Number(x.priced),x.both==null?'—':Number(x.both),
      fmt(b.median,2)+'% → '+fmt(x.median,2)+'%'];
  });
  const stale=rows.at(-1).asof===book.asof?'':'No comparison for the current book. Showing earlier dates. ';
  const note=stale+'Earlier model → candidate on the same strikes. Absolute errors versus bid/ask midpoints. The entire test expiry is excluded from calibration. '+
    (book.symbol==='SPY'?'American exercise with estimated cash dividends on ex-dates. Local fits must pass calendar and butterfly screens.':
    'Earnings dates are estimates. A test expiry between candidate dates uses ordinary interpolation.');
  return table('Expiry validation · '+rows.length+' sessions',
    ['As of','Held out','Method','Priced / eligible','Inside spread','Below 5%','Pass both','Median error'],lines,note);
}
function expiryReview(r){
  if(!r?.models)return '<section><h2>Expiry validation</h2><small>No whole-expiry check in this snapshot.</small></section>';
  const names=['SVI','SVI event','Heston','Heston regularized','Heston event'];
  const lines=names.filter(name=>name in r.models||name+'_error' in r).map(name=>{
    const m=r.models[name];
    if(!m)return [name,'—','—','—','Unavailable'];
    return [name,Number(m.priced)+' / '+Number(r.eligible),
      Number(m.inside)+' / '+Number(m.priced)+' ('+fmt(100*m.inside/m.priced,1)+'%)',
      fmt(m.rmse,3),m.bounds?.length?'Parameter limit':m.priced<r.eligible?'Partial coverage':'Full coverage'];
  });
  const note='All strikes at this expiry were withheld. OTM bid/ask midpoints, not trades. Heston event and regularized fits use weak parameter priors.'+
    (r.estimate?' Event scenario uses <a href="https://www.simianx.ai/stories/magnificent-7-earnings-dates-results-tracker" target="_blank" rel="noopener noreferrer">estimated earnings</a> on '+escapeHtml(r.estimate)+' after close. Unconfirmed.':' No event applied.');
  return table('Withheld expiry · '+escapeHtml(r.expiry),
    ['Model','Priced / eligible','Inside spread','IV RMSE (vol pts)','Coverage / warning'],
    lines.length?lines:[['Unavailable','—','—','—','Insufficient support']],note);
}
function drawVol(rows){
  clearPlot();
  const days=[...new Set(rows.map(q=>q.days))],slice=d=>rows.filter(q=>q.days===d);
  controls.innerHTML='<nav>'+['Market overview','Smile & skew','Term structure','Volatility surface'].map((v,i)=>'<button class="'+(i===volTab?'on':'')+'" data-vol="'+i+'">'+v+'</button>').join('')+'</nav>'+
    (volTab<=1?'<section class="inputs"><label>Expiry<select id="expiry" data-help="Choose an expiry, e.g. 90 days.">'+days.map(d=>'<option '+(expiry===d?'selected':'')+' value="'+d+'">'+d+' days</option>').join('')+'</select></label></section>':'');
  controls.querySelectorAll('button').forEach(b=>b.onclick=()=>{volTab=+b.dataset.vol;drawVol(rows)});
  if($('expiry'))$('expiry').onchange=()=>{expiry=+$('expiry').value;drawVol(rows)};
  const q=slice(expiry);
  if(book){
    const fitted=rows.filter(x=>x.fit!=null);
    const rmse=Math.sqrt(fitted.reduce((a,x)=>a+(100*(x.iv_mid-x.fit))**2,0)/fitted.length);
    results.innerHTML=metrics([['Spot',usd(book.spot),book.symbol],['Expiries',days.length,'Listed options'],['Observed IVs',rows.length,'OTM calls and puts'],['SVI fit RMSE',fitted.length?fmt(rmse,3):'—','In-sample · vol points']]);
    const label='DoltHub · '+book.asof+' · USD · European-equivalent IVs from out-of-the-money bid/ask midpoints. Rates are Treasury proxies.';
    if(volTab===0||volTab===2)results.innerHTML+=expiryReview(book.expiry_review)+priorityReview(book);
    if(volTab===0){
      results.innerHTML+=table('Option chain · '+q[0].expiry,['Strike','Side','Bid','Ask','Mid','IV','SVI'],q.map(x=>[usd(x.strike),x.option_type,premium(x.bid),premium(x.ask),premium(x.premium),percent(x.iv_mid),percent(x.fit)]),label);
      return;
    }
    const term=volTab===2,surface=volTab===3;
    results.innerHTML+=chartBox(surface?'SVI volatility surface':term?'Nearest forward strikes':'Smile & skew · '+q[0].expiry,label);
    if(surface){
      const usable=days.map(d=>slice(d).filter(r=>r.fit!=null)).filter(a=>a.length>=5);
      if(usable.length<2){$('plot').textContent='Two fitted expiries are needed.';return}
      const left=Math.max(...usable.map(a=>a[0].log_moneyness)),right=Math.min(...usable.map(a=>a.at(-1).log_moneyness));
      if(left>=right){$('plot').textContent='No overlapping strikes for the fitted expiries.';return}
      const xs=Array.from({length:41},(_,i)=>left+(right-left)*i/40);
      // Older snapshots only have point marks. Do not invent the intervening smile.
      if(usable.some(a=>!Array.isArray(a[0].svi)||a[0].svi.length!==5||!a[0].svi.every(Number.isFinite))){
        const pts=usable.flat();
        plot([{type:'scatter3d',mode:'markers',x:pts.map(p=>p.log_moneyness),y:pts.map(p=>p.days),z:pts.map(p=>100*p.fit),marker:{size:3}}],'','',{scene:{xaxis:{title:'Log(K/F)'},yaxis:{title:'Days'},zaxis:{title:'Fitted IV % · points only'}}});
        return;
      }
      function at(a,x){
        const [level,b,rho,m,sigma]=a[0].svi,u=x-m;
        const w=level+b*(rho*u+Math.hypot(u,sigma));
        return w>0?100*Math.sqrt(w*365/a[0].days):null;
      }
      const axis=text=>({title:{text},gridcolor:'#486377'});
      plot([{type:'surface',colorscale:'Viridis',x:xs,y:usable.map(a=>a[0].days),z:usable.map(a=>xs.map(x=>at(a,x))),colorbar:{title:{text:'IV %'}}}],'','',{scene:{xaxis:axis('Log(K/F)'),yaxis:axis('Days'),zaxis:axis('IV %')},margin:{t:0,b:10,l:5,r:5}});
    }else{
      const pts=term?days.map(d=>nearest(slice(d),x=>Math.abs(x.log_moneyness))):q;
      const x=pts.map(r=>term?r.days:r.log_moneyness);
      plot([trace(x,pts.map(r=>r.fit==null?null:100*r.fit),'SVI'),trace(x,pts.map(r=>100*r.iv_mid),'Observed','markers','#ffbd7a')],term?'Days to expiry':'Log(K/F)','IV (%)');
    }
    return;
  }
  const atm=days.map(d=>slice(d).find(r=>r.log_moneyness===0)),held=rows.filter(r=>r.held_out);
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

function ticketQuote(params,price){
  const message=book?'The reference below has its own terms. Supply a separate quote for this exact ticket.':'Synthetic ticket. The dated reference below is independent of these settings.';
  addQuotePanel(results,kind,price,'<p>'+message+'</p>',book?.asof);
}
