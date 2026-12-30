const $=id=>document.getElementById(id);
const tabs=['Equity derivatives','Volatility','Risk analytics','Valuation control','P&L Attribution','Trading strategies'];
const hasNumber=x=>x!=null&&String(x).trim()!==''&&Number.isFinite(+x);
const fmt=(x,j=2)=>hasNumber(x)?(+x).toLocaleString('en-US',{minimumFractionDigits:j,maximumFractionDigits:j}):'—';
const usd=(x,j=2)=>!hasNumber(x)?'—':(+x<0&&Math.abs(x)>=.5*10**(-j)?'−$':'$')+fmt(Math.abs(+x),j);
const stock=x=>usd(x,2),premium=x=>usd(x,4),position=x=>usd(x,2);
const percent=(x,j=2)=>!hasNumber(x)?'—':fmt(+x*100,j)+'%';
const numeric=x=>x===null||x===undefined||x===''?'—':fmt(x,4);
function dateText(value){
  if(!value)return 'Unavailable';
  const d=new Date(value);
  if(Number.isNaN(d.getTime()))return String(value);
  return new Intl.DateTimeFormat('en-GB',{day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'}).format(d);
}
function buttons(id,names,index,fn){
  $(id).className='switch';
  $(id).innerHTML=names.map((t,i)=>'<button class="'+(i===index?'on':'')+'" aria-pressed="'+(i===index)+'">'+t+'</button>').join('');
  [...$(id).children].forEach((b,i)=>b.onclick=()=>{fn(i);render()});
}
function metrics(items,c=''){
  return '<section class="metrics '+c+'">'+items.map(([k,v,t,color])=>'<div><small>'+k+'</small><div class="num '+(color||'')+'">'+v+'</div><small>'+t+'</small></div>').join('')+'</section>';
}
function table(title,heads,rows,note='',className=''){
  return '<section><h2>'+title+'</h2><div class="scroll"><table class="'+className+'">'+[heads,...rows].map((row,i)=>'<tr>'+row.map(c=>i?'<td>'+c+'</td>':'<th>'+c+'</th>').join('')+'</tr>').join('')+'</table></div>'+ (note?'<small class="note">'+note+'</small>':'')+'</section>';
}
function chart(title,a,b){return '<section class="night"><div class="row"><h2>'+title+'</h2><div id="chartControls"></div></div><div class="legend"><span>'+a+'</span><span>'+b+'</span></div><div class="plot" id="plot"></div><div class="row"><small id="axis"></small><div id="rangeControls"></div></div></section>'}
function selectOptions(items,selected,value=x=>x.value,label=x=>x.label){
  return items.map(x=>'<option value="'+escapeHtml(value(x))+'"'+(value(x)===selected?' selected':'')+'>'+escapeHtml(label(x))+'</option>').join('');
}
function escapeHtml(value){return String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}

// Contextual help for dynamically mounted tickets and portfolio controls.
(()=>{
 const hints={
 plotTime:'Time elapsed in the scenario. Try Expiry for the final payoff.',
 plotScale:'Amount per share or scaled by quantity. Try Total position for the whole trade.',
 instrument:'Choose the payoff to price. Try European Option first.',
 symbol:'Stock symbol used for the market snapshot. Try NVDA.',
 kind:'A call benefits above the strike, a put below. Try Call.',
 contractMode:'Listed uses chain terms. Choose Custom for a strike such as 265.',
 side:'Long buys the option. Short sells it. Try Long.',
 marketMode:'Snapshot loads quotes. Manual uses your inputs, such as spot 265.',
 expiry:'Choose a listed expiry or enter a future custom date, e.g. 2027-06-18.',
 days:'Calendar days remaining until expiry, e.g. 30.',
 listedStrike:'Exercise price in dollars per share, e.g. 265.',
 strike:'Exercise level in the units of the underlying, e.g. 265.',
 entry:'Premium per share used for P&L, e.g. 9.25.',
 contracts:'Number of contracts, e.g. 2.',
 multiplier:'Units per contract. For example, 100 shares.',
 spot:'Underlying price in dollars, e.g. 265.',
 vol:'Annual implied volatility in percent. Enter 30 for 30%.',
 rate:'Annual interest rate in percent. Enter 4.25 for 4.25%.',
 dividend_yield:'Annual dividend yield in percent. Enter 1 for 1%.',
 selectionMode:'Choose a preset such as Standard or set the engine manually.',
 engine:'Pricing algorithm. Try Black–Scholes–Merton for a European call.',
 volModel:'Source of implied volatility. Try SVI for a fitted smile.',
 paths:'Number of simulated paths, e.g. 100000. More paths typically reduce sampling noise.',
 seed:'Random number seed. Reuse 42 to repeat the same draws.',
 steps:'Tree subdivisions to expiry, e.g. 1000.',
 timeSteps:'Time grid intervals for numerical pricing, e.g. 400.',
 spaceSteps:'Price grid intervals for numerical pricing, e.g. 800.',
 stepsPerDay:'Simulation subdivisions per day, e.g. 2.',
 mcMethod:'Sampling scheme. Try antithetic variates for paired shocks.',
 payout:'Amount paid on a successful trigger, e.g. 10 dollars or 1 share.',
 payout_type:'Delivery on trigger. Choose cash for a fixed dollar payment.',
 width:'Strike separation for the replicating spread, e.g. 1 dollar.',
 barrier:'Touch level in dollars. For spot 100, try 90 for a down barrier.',
 barrier_type:'Down or up sets the touch direction. For example, down_out cancels on a downward touch.',
 monitoring:'When the threshold is checked. For example, continuous checks throughout the life.',
 already_hit:'Prior barrier status. A new trade starts with no prior touch. Choose Unknown if past observations are missing.',
 tickers:'Underlying symbols in order, e.g. NVDA,AMZN.',
 weights:'Basket fractions in ticker order, e.g. 0.6,0.4 for 60% and 40%.',
 correlation:'One row per asset, separated by semicolons. For two names use 1,0.4;0.4,1.',
 override_spots:'Optional dollar prices in ticker order, e.g. 265,270.',
 override_yields:'Optional annual dividend yields as decimals, e.g. 0.01,0.',
 vols:'Optional annual volatilities as decimals, e.g. 0.3,0.25.',
 strike_vol:'Contract volatility as a decimal, e.g. 0.25 for 25%.',
 observations:'Scheduled observation count, e.g. 252 for a year of daily returns.',
 annualization:'Periods in one year, e.g. 252 trading days.',
 observed_prices:'Chronological fixings used for realized returns, e.g. 100,101,99.',
 remaining_days:'Days left in the unobserved period, e.g. 20.',
 remaining_variance:'Annualized forward variance. Enter 0.04 for 20% volatility squared.',
 initial_spots:'Initial reference prices in ticker order, e.g. 265,270.',
 observation_days:'Increasing observation days from inception, e.g. 90,180,270,365.',
 coupon:'Coupon per observation as a fraction of principal. Enter 0.02 for 2%.',
 coupon_barrier:'Minimum performance for coupon payment. Enter 0.8 for 80% of initial.',
 call_barrier:'Early redemption threshold. Enter 1 for 100% of initial.',
 knock_in:'Protection threshold. Enter 0.6 for 60% of initial.',
 memory:'Whether missed coupons can be recovered later. Try Yes.',
 missed_coupons:'Unpaid coupons carried forward, e.g. 0 for a new note.',
 volMaturity:'Expiry used for the smile. Try the available tenor closest to 30 days.',
 wingView:'Near forward compares matching log-moneyness. Choose Full range to inspect extreme strikes.',
 pnlPortfolio:'Choose Synthetic demo for examples or Upload trades for your own positions.',
 pnlCase:'Select a synthetic market event. Try case 3 for falling spot and rising IV.',
 pnlMethod:'Primary explanation for the run. Try Full revaluation to reprice successive moves.',
 pnlOpen:'Opening snapshot label, e.g. scenario-open. This does not fetch historical prices.',
 pnlClose:'Closing snapshot label, e.g. scenario-close.',
 pnlSpotMove:'Dollar change in spot. Enter -3 for a three-dollar drop.',
 pnlVolMove:'IV change in volatility points. Enter 2 to move from 25% to 27%.',
 pnlRateMove:'Decimal change in rates. Enter 0.001 for +10 basis points.',
 pnlDividendMove:'Decimal yield change. Enter 0.005 for +50 basis points.',
 pnlTimeMove:'Calendar days elapsed. Enter 3 for Friday to Monday.',
 mark:'Independent price for identical terms and units, e.g. 9.25 per share for a vanilla option.'
 };
 hints.productTicker=hints.volTicker=hints.symbol;
 hints.option_type=hints.kind;hints.volModelLab=hints.volModel;
 const tip=document.createElement('div');tip.id='fieldTip';tip.hidden=true;tip.setAttribute('role','tooltip');document.body.append(tip);
 let owner;
 function hide(){tip.hidden=true;owner=null}
 function add(label){
   const chart=label.matches('#plotTime,#plotScale');
   if(!chart&&label.querySelector('.fieldHint'))return;
   const input=chart?label:label.querySelector('input,select,#kind,#contractMode,#marketMode,#side');
   if(!input)return;
   const k=input.dataset.field||input.id||'mark';
   let message=input.dataset.help||hints[k];
   if(k==='notional')message=label.textContent.includes('Variance')?'Variance payoff scale. Try 1 per unit of variance.':'Principal per note in dollars, e.g. 1000.';
   if(label.closest('#productFields')&&document.querySelector('[data-field="coupon_barrier"]')){
     if(k==='monitoring')message='When downside protection is checked. Try maturity for a final-date test.';
     if(k==='already_hit')message='Has protection already been breached? Choose No for a new note.';
   }
   if(input.type==='file')message=label.textContent.includes('Trade')?'Open positions with unique IDs. Try trade_book.csv from examples.':'One day of signed position values and cash. Try daily_close.csv from examples.';
   if(!message)return;
   const icon=document.createElement('span');icon.className='fieldHint';icon.tabIndex=0;icon.textContent='?';
   icon.setAttribute('role','button');icon.setAttribute('aria-label','Help for '+label.firstChild.textContent.trim());icon.setAttribute('aria-describedby','fieldTip');
   function show(){
     owner=icon;tip.textContent=message;tip.hidden=false;
     const r=icon.getBoundingClientRect();
     tip.style.left=Math.max(6,Math.min(r.left-12,innerWidth-tip.offsetWidth-8))+'px';
     tip.style.top=(r.bottom+tip.offsetHeight+8<innerHeight?r.bottom+6:r.top-tip.offsetHeight-6)+'px';
   }
   icon.onmouseenter=icon.onfocus=show;icon.onmouseleave=icon.onblur=hide;
   icon.onclick=e=>{e.stopPropagation();e.preventDefault();show()};
   icon.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();show()}};
   if(chart)input.after(icon);else input.before(icon);
 }
 function scan(node){
   if(node.nodeType!==1||node.closest('.js-plotly-plot,svg'))return;
   if(node.matches('label,#plotTime,#plotScale'))add(node);
   else node.querySelectorAll('label').forEach(add);
 }
 scan(document.body);
 new MutationObserver(records=>{
   if(owner&&!owner.isConnected)hide();
   for(const record of records)record.addedNodes.forEach(scan);
 }).observe(document.body,{childList:true,subtree:true});
 document.addEventListener('pointerdown',e=>{if(e.target!==owner)hide()},true);
 document.addEventListener('keydown',e=>{if(e.key==='Escape')hide()});
 window.addEventListener('scroll',hide,true);
})();

// Identical units and observation times are essential for a meaningful spread check.
const quoteRequirements={
  american:'Match exercise style, deliverable, expiry, strike and side.',
  european:'Match European exercise and settlement. US stock options allow early exercise.',
  barrier:'Match direction, monitoring, rebate and prior barrier touches.',
  digital:'Match the payout, trigger, settlement and expiry.',
  basket:'Match constituents, weights, currency, strike and expiry.',
  autocallable:'Match denomination, initial fixings, observation dates, barriers, issuer and coupon history.',
  variance:'Use the swap PV in dollars at the same notional, strike and accrual. A volatility quote or futures settlement has different units.',
  convertible:'Match the bond identifier, conversion terms, accrued interest and face amount.',
  asian:'Match averaging dates, weights and past fixings.',
  lookback:'Match monitoring dates, historical extreme and strike convention.'
};
function spreadComparison(price,bid,ask,note){
  const mid=(bid+ask)/2, delta=price-mid;
  return table('Model vs market',['Bid','Ask','Midpoint','FoMo','Model − mid','Gap / |mid|','Spread'],
    [[premium(bid),premium(ask),premium(mid),premium(price),premium(delta),
      mid?percent(delta/Math.abs(mid)):'—',price<bid?'Below bid':price>ask?'Above ask':'Inside spread']],escapeHtml(note));
}
function addQuotePanel(target,product,price,reference='',day=''){
  if(!Number.isFinite(price))return;
  const panel=document.createElement('section');
  panel.className='quote-panel';
  panel.innerHTML='<h2>Your ticket</h2>'+
    (reference||'<p>No matched two-sided quote loaded for this ticket.</p>')+
    '<small>'+escapeHtml(quoteRequirements[product]||'Check all payoff terms and units.')+'</small>'+
    '<details><summary>Compare a separate broker or website quote</summary>'+
    '<form><div class="inputs">'+
    '<label>Source and contract ID<input name="broker" required maxlength="150"></label>'+
    '<label>Quote date<input name="day" type="date" required></label>'+
    '<label>Bid ($)<input name="bid" type="number" step="any" required></label>'+
    '<label>Ask ($)<input name="ask" type="number" step="any" required></label></div>'+
    '<label><input name="matched" type="checkbox" style="width:auto" required> I checked the terms, valuation time and USD units against this ticket.</label> '+
    '<button type="submit">Compare quote</button></form><div role="status"></div></details>';
  target.append(panel);
  const form=panel.querySelector('form'),out=panel.querySelector('[role=status]');
  if(day)Object.assign(form.elements.day,{min:day,max:day,value:day});
  form.oninput=()=>out.replaceChildren();
  form.onsubmit=e=>{
    e.preventDefault();
    const f=form.elements,b=f.bid.valueAsNumber,a=f.ask.valueAsNumber;
    if(!f.broker.value.trim()||!Number.isFinite(a+b)||a<b||(product!=='variance'&&(b<0||a<=0))){
      out.textContent='Check the source and bid/ask range.';return;
    }
    out.innerHTML=spreadComparison(price,b,a,'User supplied · '+f.broker.value+' · '+f.day.value+' · Terms and timing confirmed by user only.');
  };
}
