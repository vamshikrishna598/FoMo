// Internal validation bands, in percent. Used only after the model returns.
const priceLimits = Object.freeze({
  european:[0.5,1], american:[0.5,1.5], asian:[1,3], digital:[1,3],
  barrier:[1,3], variance:[1,3], autocallable:[0.5,2], basket:[1,3], lookback:[1,3]
});
function limitText(key){
  const [excellent,limit]=priceLimits[key];
  return 'Excellent below '+excellent+'% · tolerance up to '+limit+'% · review above '+limit+'%';
}
function signedGap(n){
  return n==null?'—':(n>0?'+':'')+n.toFixed(2)+'%';
}
function assessPrice(key,row){
  const [excellent,limit]=priceLimits[key];
  const {bid,ask,price,market}=row;
  const book=Number.isFinite(bid)&&Number.isFinite(ask)&&bid>0&&ask>=bid;
  const invalid=!!row.bookIssue||(!book&&(bid!=null||ask!=null));
  const prior=String(row.timing||'').startsWith('Earlier');
  const validPrice=Number.isFinite(price)&&price>=0;
  const hasMarket=Number.isFinite(market)&&market>0;
  const mid=book?(bid+ask)/2:null;
  const wide=book&&50*(ask-bid)/mid>limit+1e-9;
  const usable=book&&!prior&&!invalid;
  const inside=validPrice&&book&&price>=bid-1e-12&&price<=ask+1e-12;
  const position=!book||!validPrice?'—':inside?'Inside':price<bid?'Below bid':'Above ask';
  const proxy=['proxy','related'].includes(row.basis)||['Issuer estimate','Future estimate','Replication'].includes(row.quality);
  const missing=!validPrice||!hasMarket||row.skip||['model','unavailable'].includes(row.basis);
  const tradeGap=missing?null:100*(price/market-1);
  const midGap=missing||!usable?null:100*(price/mid-1);
  const gap=midGap??tradeGap;
  const size=Math.abs(gap);
  const band=gap==null?'Unverified':size>limit+1e-9?'Review':size<excellent-1e-9?'Excellent':'Within tolerance';
  const timing=prior?'Earlier quote':book?(row.timing||'Two-sided'):row.quality==='Trade'?'Trade only':'Single mark';
  const evidence=row.basis==='related'?'Related only':proxy?'Benchmark':missing?'Unverified':row.quality==='Trade'?'Direct':row.basis==='direct'?'Direct':'Reference';
  const quality=invalid?'Invalid quote':missing?evidence:evidence+' · '+timing+(wide?' · Wide':'');
  const reliable=usable&&!wide&&!proxy&&!missing&&['Close','Same minute'].includes(row.timing);
  const result=missing||invalid?'Unverified':proxy?'Benchmark · '+band:
    reliable&&inside?'Market consistent':prior?'Earlier quote · '+band:band;
  const tone=invalid||band==='Review'?'breach':missing||proxy?'neutral':reliable&&inside?'pass':'review';
  return {book,position,inside,quality,result,tone,tradeGap,midGap,band,limit,wide,prior,
    tradeFlag:tradeGap!=null&&Math.abs(tradeGap)>limit+1e-9};
}
function displayCheck(key, c=comparisons[key]){
  const target=$('comparison'), live=typeof startDesk==='function';
  const value=x=>x==null?'—':Number(x).toFixed(Math.abs(x)<1?5:3);
  const gap=c.skip||c.market==null||c.price==null?null:c.price-c.market;
  const pct=gap==null?null:100*gap/c.market;
  const prefix=gap>0?'+':'';
  const check=assessPrice(key,c);
  const spread=check.book;
  const status=check.result;
  const fields=[[c.label,value(c.market)],['FoMo reference',value(c.price)],['Absolute gap',gap==null?'—':value(Math.abs(gap))],['Model − market (%)',pct==null?'—':prefix+pct.toFixed(2)+'%']];
  const detail=spread?'Bid '+value(c.bid)+'  /  Ask '+value(c.ask)+'  ·  ':'';
  target.innerHTML='<section class="check"><div class="checkhead"><div><div class="eyebrow">Market comparison · '+(c.basis?'Daily · ':'Archive · ')+c.date+(c.date.endsWith('Dec')?' 2026':'')+'</div><h2>'+c.name+'</h2><small>'+c.code+' · '+c.unit+'</small></div><span class="badge '+check.tone+'">'+status+'</span></div>'+
    '<div class="figures">'+fields.map(([k,v])=>'<div><small>'+k+'</small><strong>'+v+'</strong></div>').join('')+'</div>'+
    '<small>'+detail+(live?'Independent reference contract. Editing the ticket above does not change its terms.':'Dated reference contract · fixed inputs')+'</small>'+
    (c.model_iv==null?'':'<p><b>Calibration IV '+(100*c.model_iv).toFixed(2)+'%</b> · Market-implied IV '+(100*c.diagnostic_iv).toFixed(2)+'% (diagnostic only)</p>')+
    '<p>'+c.note+'</p><details><summary>Pricing inputs and sensitivity</summary><ul>'+c.inputs.map(x=>'<li>'+x+'</li>').join('')+'</ul>'+
    Object.entries(c.scenarios).map(([k,v])=>'<small>'+k+' · '+value(v)+'</small>').join('')+'</details>'+
    '<div class="footlinks">'+Object.entries(c.sources).map(([k,v])=>'<a target="_blank" rel="noopener noreferrer" href="'+v+'">'+k+' ↗</a>').join('')+'</div><div class="extras"></div></section>';
  const info=document.createElement('p');
  info.className='checkLimits';
  info.textContent='Market data quality · '+check.quality+(spread?' · '+check.position:'')+(check.midGap!=null?' · Midpoint gap '+signedGap(check.midGap):'')+'  |  '+limitText(key);
  target.querySelector('.figures').after(info);
  contractChecks(target,key,c);
  if(!live)return;
  const extra=target.querySelector('.extras');
  if(key==='american'){
    extra.innerHTML='<details><summary>Test additional American options on the selected stock</summary><button id="moreQuotes">Load withheld strikes</button><p id="validationStatus" role="status"></p><div id="batchControls"></div><div id="batchResults"></div></details>';
    $('moreQuotes').onclick=loadValidation;
  }
  if(!c.basis&&key==='digital'){
    extra.innerHTML='<button>Check Kalshi · Dec 28 close</button> <small role="status"></small>';
    extra.querySelector('button').onclick=async function(){
      this.disabled=true;
      const output=extra.querySelector('small');output.textContent='Checking the minute ending at 16:00 ET…';
      try{
        const q=await (await fetch('/api/session/binary')).json();
        if(q.ticker!==c.code||q.end!==1798491600||!(q.bid>0&&q.bid<=q.ask&&q.ask<1)||!q.source.startsWith('https://external-api-read.kalshi.com/'))throw Error();
        if(!extra.isConnected)return;
        displayCheck(key,{...c,bid:q.bid,ask:q.ask,market:(q.bid+q.ask)/2,date:'28 Dec',label:'Minute midpoint',skip:false,
          note:'Dec 28 closing-minute benchmark. Exact synchronization with the SPX closing quotes is unconfirmed.',
          inputs:c.inputs.slice(1),sources:{...c.sources,'Minute data':q.source}});
      }catch{output.textContent='No matching historical minute verified. Gap withheld.';this.disabled=false}
    };
  }
  if(!c.basis&&key==='variance'){
    extra.innerHTML='<details><summary>Reprice with an independent SPX option strip</summary><p>Use Dec 29 closing European quotes for Jan 15, 2027 PM. Enter strike, side, bid, ask in CSV format, one row per strike without a header. Include at least five out-of-the-money strikes per wing. Thin wings can understate variance.</p><form><div class="inputs"><label>Forward<input type="number" name="fwd" min="1" step="any" required></label><label>Continuous rate (%)<input name="rate" type="number" min="-5" max="25" step="any" required></label></div><textarea name="strip" aria-label="European option quotes" required placeholder="strike,put or call,bid,ask"></textarea><label><input type="checkbox" required> I verified the date, expiry, source and settlement convention.</label><p><button>Calculate strip benchmark</button></p></form><p role="status"></p></details>';
    const out=extra.querySelector('[role=status]');
    extra.querySelector('form').oninput=()=>out.textContent='';
    extra.querySelector('form').onsubmit=async function(e){
      e.preventDefault();const f=this.elements, raw=f.strip.value;
      const rows=raw.trim().split(/\r?\n/).map(l=>l.split(',').map(x=>x.trim().toLowerCase()));
      const data=()=>JSON.stringify({forward:+f.fwd.value,rate:+f.rate.value/100,rows});
      const body=data();out.textContent='Calculating…';
      try{
        const res=await fetch('/api/session/strip',{method:'POST',headers:{'Content-Type':'application/json'},body});
        const x=await res.json();
        if(!res.ok)throw Error(typeof x.detail==='string'?x.detail:'Check the quote rows and sides.');
        if(body!==data()||raw!==f.strip.value)return;
        out.textContent='User strip · '+rows.length+' strikes · '+x.inputs[2]+' · FoMo '+value(x.price)+' vs '+value(x.market)+' · gap '+(100*(x.price/x.market-1)).toFixed(2)+'%. '+x.note;
      }catch(err){out.textContent=err.message}
    };
  }
}


function showSession(key,rows,day,failed){
 const target=$('comparison');
 const raw=rows?.[key];
 const usable=raw&&raw.date===day&&raw.kind===key;
 function show(archive){
   if(archive)displayCheck(key);
   else if(usable){
     const esc=x=>{const node=document.createElement('span');node.textContent=String(x);return node.innerHTML.replaceAll('"','&quot;')};
     const c={...raw,scenarios:{},sources:{},inputs:raw.inputs.map(esc)};
     for(const field of ['date','name','unit','code','note','label'])c[field]=esc(raw[field]);
     for(const [name,url] of Object.entries(raw.sources)){
       if(typeof url==='string'&&url.startsWith('https://'))c.sources[esc(name)]=esc(url);
     }
     if(key==='asian'&&c.checks?.[0]?.market===c.market&&c.checks[0].price===c.price){
       const q=c.checks[0];
       Object.assign(c,{bid:q.bid,ask:q.ask,timing:q.timing,bookIssue:q.bookIssue});
     }
     displayCheck(key,c);
   }else target.innerHTML='<section class="check"><h2>Market comparison</h2><p>No comparison was published for this snapshot. No previous price has been substituted.</p></section>';
   if(!target.querySelector(".paired"))contractChecks(target,key,{});
   const tools=document.createElement('div');tools.className='session-tools';
   const label=document.createElement('small');
   const old=Date.now()-Date.parse(day+'T23:59:59Z')>4*86400000;
   label.textContent=archive?'Historical example · separate contract and date':(failed?'Refresh unavailable · ':'')+(old?'Stale snapshot · ':'')+'Snapshot '+(day||'unavailable')+' · end of day';
   if(old||failed)label.style.color='#935414';
   const btn=document.createElement('button');btn.textContent=archive?'Return to daily comparison':'Inspect historical example';
   btn.onclick=()=>show(!archive);
   tools.append(label,btn);
   target.querySelector('.check').append(tools);
 }
 show(false);
}
function contractChecks(target,key,card){
  const saved=datedChecks[key];
  if(!saved)return;
  const group=document.createElement('section');
  group.className='check paired';
  const add=(parent,tag,label)=>{
    const el=document.createElement(tag);
    el.textContent=label;
    parent.append(el);
    return el;
  };
  const linked=(cell,text,url)=>{
    if(typeof url!=='string'||!url.startsWith('https://')){cell.textContent=text;return}
    const a=add(cell,'a',text);
    a.href=url;a.rel='noopener noreferrer';a.target='_blank';
  };
  const draw=(rows,title,note)=>{
    add(group,'div',title).className='eyebrow';
    const wrap=add(group,'div','');
    wrap.className='priceScroll';wrap.tabIndex=0;
    const table=add(wrap,'table','');
    table.setAttribute('aria-label',title);
    const head=table.createTHead().insertRow();
    for(const label of ['Instrument','Estimate','Last trade','Trade gap','Bid / ask','Spread','Mid gap','Result','Data quality'])add(head,'th',label).scope='col';
    const body=table.createTBody();
    const fmt=n=>n.toFixed(n<1?5:3);
    for(const row of rows){
      const a=assessPrice(key,row);
      const tr=body.insertRow();
      linked(tr.insertCell(),row.name,row.url);
      tr.insertCell().textContent=fmt(row.price);
      tr.insertCell().textContent=a.tradeGap==null?'—':fmt(row.market);
      const diff=tr.insertCell();
      diff.textContent=signedGap(a.tradeGap);
      if(a.tradeFlag){diff.className='breach';diff.textContent+=' · Review'}
      linked(tr.insertCell(),a.book?fmt(row.bid)+' / '+fmt(row.ask):'—',row.bookSource);
      tr.insertCell().textContent=a.prior?'Earlier · '+a.position:a.position;
      tr.insertCell().textContent=signedGap(a.midGap);
      add(tr.insertCell(),'span',a.result).className='badge '+a.tone;
      tr.insertCell().textContent=a.quality+(row.quality&&row.quality!=='Trade'?' · '+row.quality:'');
    }
    add(group,'small',note);
  };
  add(group,'h2','Contract checks');
  add(group,'p',limitText(key)).className='checkLimits';
  const fresh=Array.isArray(card.checks)?card.checks.filter(r=>r&&Number.isFinite(r.price)&&r.price>=0).slice(0,2):[];
  if(fresh.length)draw(fresh,'Snapshot · '+card.date,card.checkNote||(key==='asian'?'Target quotes are excluded. Strike mismatch remains.':'Trades may predate closing inputs. Both target sides are held out.'));
  if(fresh.length<2)draw(saved.rows,'Historical examples · December 2026 · fixed inputs',saved.note);
  const help=add(group,'details','');
  add(help,'summary','How to read these checks');
  add(help,'p','Signed gaps use the reference as denominator. The result uses a matched midpoint where available. With no matched quote it uses the displayed trade or mark. Trade gaps above tolerance are highlighted separately. Earlier quotes are informational only.');
  add(help,'p','Market consistent requires a direct, aligned quote with the model inside the spread. Wide means the half-spread exceeds the product tolerance. EOD quotes lack confirmed execution-time alignment. Benchmarks cannot validate a different payoff. These examples do not follow ticket edits.');
  target.append(group);
}

// Frozen contract replay
const datedChecks = {
  "european": {
    "note": "29 Dec \u00b7 NIFTY points \u00b7 25 Jan expiry. Peer strike closes 25,350 and 25,450. Assumed INR rate 6%.",
    "rows": [
      {
        "name": "NIFTY27JAN25400CE",
        "price": 335.5538525623124,
        "market": 345.0,
        "quality": "Trade",
        "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv.zip"
      },
      {
        "name": "NIFTY27JAN25400PE",
        "price": 336.0788525623102,
        "market": 330.0,
        "quality": "Trade",
        "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv.zip"
      }
    ]
  },
  "american": {
    "note": "29 Dec \u00b7 USD per share \u00b7 SPY 29 Jan expiry. CRR with 1,000 steps and neighboring 729 put and 744 call mids. Both 736 sides withheld.",
    "rows": [
      {
        "name": "SPY 736 put",
        "price": 9.754302530177506,
        "market": 9.6,
        "quality": "Trade",
        "url": "https://chartexchange.com/symbol/opra-spy20270129p736/historical/",
        "bid": 9.57,
        "ask": 9.69,
        "timing": "EOD",
        "bookSource": "https://www.dolthub.com/repositories/post-no-preference/options"
      },
      {
        "name": "SPY 736 call",
        "price": 12.526255132598042,
        "market": 12.54,
        "quality": "Trade",
        "url": "https://chartexchange.com/symbol/opra-spy20270129c736/historical/",
        "bid": 12.54,
        "ask": 12.64,
        "timing": "EOD",
        "bookSource": "https://www.dolthub.com/repositories/post-no-preference/options"
      }
    ]
  },
  "asian": {
    "note": "29 Dec \u00b7 HKD per Tencent warrant. Same-issuer 20160 for 13020. Equal IV blend of 20160 and 13249 for 20540. Strike risk remains.",
    "rows": [
      {
        "name": "HK 13020 \u00b7 465 call",
        "price": 0.019861779106380647,
        "market": 0.02,
        "quality": "Trade",
        "url": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm",
        "bid": 0.019,
        "ask": 0.02,
        "timing": "Close",
        "bookSource": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm"
      },
      {
        "name": "HK 20540 \u00b7 418 call",
        "price": 0.1677287434984884,
        "market": 0.165,
        "quality": "Trade",
        "url": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm",
        "bid": 0.164,
        "ask": 0.165,
        "timing": "Close",
        "bookSource": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm"
      }
    ]
  },
  "digital": {
    "note": "USD per $1. KXINXU 7,400 minus 7,425 YES quotes at 09:30 ET. Synthetic leg ranges $0.23\u20130.30 and $0.30\u20130.35 before fees. VIX1D estimates 0.2040 and 0.2734. Targets traded 4 and 28 seconds later.",
    "rows": [
      {
        "name": "28 Dec \u00b7 B7412",
        "price": 0.265,
        "market": 0.28,
        "quality": "Replication",
        "url": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC28H1600-B7412&limit=1000",
        "bid": 0.28,
        "ask": 0.29,
        "timing": "Same minute",
        "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC28H1600-B7412/candlesticks?start_ts=1798467600&end_ts=1798468200&period_interval=1"
      },
      {
        "name": "29 Dec \u00b7 B7412",
        "price": 0.32499999999999996,
        "market": 0.31,
        "quality": "Replication",
        "url": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC29H1600-B7412&limit=1000",
        "bid": 0.31,
        "ask": 0.34,
        "timing": "Earlier by 60s",
        "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC29H1600-B7412/candlesticks?start_ts=1798554000&end_ts=1798554600&period_interval=1"
      }
    ]
  },
  "barrier": {
    "note": "29 Dec \u00b7 HKD per Lenovo bull certificate. SG funding implied by 58007 and 55246. Separate residual-value scenarios at 62% volatility give 0.04079 and 0.06638. Neither validates a zero-rebate barrier.",
    "rows": [
      {
        "name": "HK 56804",
        "price": 0.045,
        "market": 0.044,
        "quality": "Issuer estimate",
        "url": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm",
        "bid": 0.044,
        "ask": 0.045,
        "timing": "Close",
        "bookSource": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm"
      },
      {
        "name": "HK 61232",
        "price": 0.07,
        "market": 0.07,
        "quality": "Issuer estimate",
        "url": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm",
        "bid": 0.069,
        "ask": 0.071,
        "timing": "Close",
        "bookSource": "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d261229e.htm"
      }
    ]
  },
  "variance": {
    "note": "28 Dec \u00b7 Cboe futures in variance points. Realized SPX returns plus total variance interpolated from VIX9D, VIX and VIX3M. Separate from OTC swaps.",
    "rows": [
      {
        "name": "VA Jan 15",
        "price": 318.5506756083672,
        "market": 315,
        "quality": "Future estimate",
        "url": "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VA/VA_2027-01-15.csv"
      },
      {
        "name": "VA Feb 19",
        "price": 354.9786501951364,
        "market": 364.5,
        "quality": "Future estimate",
        "url": "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VA/VA_2027-02-19.csv"
      }
    ]
  },
  "lookback": {
    "note": "29 Dec \u00b7 31 days \u00b7 USD. No matching transaction verified. Links show vanilla calibration sources. Fixed ATM strike, continuous running high.",
    "rows": [
      {
        "name": "SPY call",
        "price": 22.034647289645957,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      },
      {
        "name": "MSFT call",
        "price": 43.54655830548483,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      }
    ]
  },
  "basket": {
    "note": "29 Dec \u00b7 31 days \u00b7 USD. No matching transaction verified. Links show vanilla calibration sources. Equal weights, ATM call, assumed 0.50 correlation.",
    "rows": [
      {
        "name": "SPY + MSFT",
        "price": 14.692681621347456,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      },
      {
        "name": "SPY + AAPL",
        "price": 9.420705337846874,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      }
    ]
  },
  "autocallable": {
    "note": "29 Dec \u00b7 31 days \u00b7 USD. No matching transaction verified. Links show vanilla calibration sources. Per 100 face, days 15 and 31, 1% coupon at 80%, call at par and daily 60% knock-in.",
    "rows": [
      {
        "name": "SPY note",
        "price": 101.20324338993456,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      },
      {
        "name": "MSFT note",
        "price": 101.20148663109481,
        "market": null,
        "quality": "Model only",
        "url": "https://www.dolthub.com/repositories/post-no-preference/options"
      }
    ]
  }
};
