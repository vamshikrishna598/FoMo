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
  if(key==='digital'&&c.opening){
    target.replaceChildren();
    contractChecks(target,key,c);
    return;
  }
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


function tradedPanel(target,key,study,failed){
  const isNote=key==='autocallable';
  const rows=study?.rows?.length?study.rows:(typeof tradeExamples==='undefined'?[]:tradeExamples[key]);
  const section=document.createElement('section');
  section.className='check paired executed';
  target.replaceChildren(section);
  function add(parent,tag,text,css=''){
    const el=document.createElement(tag);
    el.textContent=text;el.className=css;parent.append(el);return el;
  }
  function link(parent,label,url){
    if(typeof url!=='string'||!url.startsWith('https://'))return add(parent,'span',label);
    const a=add(parent,'a',label);a.href=url;a.rel='noopener noreferrer';a.target='_blank';
  }
  const current=r=>!failed&&study?.session===r.day&&Date.now()-Date.parse(r.day+'T23:59:59Z')<4*86400000;
  const count=rows.filter(current).length;
  add(section,'div','Market comparison · '+(isNote?'EuroTLX · EUR per 100 face':'DJX · index points'),'eyebrow');
  add(section,'h2',isNote?'Stellantis memory autocallables':'Dow 30 basket options');
  add(section,'p',study?'Trade session '+study.session+' · '+count+' of 2 current'+(count<2?' · Earlier results are historical only.':''):'Historical trades · Daily feed unavailable.','checkLimits');
  add(section,'small',limitText(key)+'. Reference contracts are independent of the ticket above.');
  const wrap=add(section,'div','','priceScroll');wrap.tabIndex=0;
  const table=add(wrap,'table','');table.setAttribute('aria-label',key+' executed prices');
  const head=table.createTHead().insertRow();
  for(const title of ['Contract','Trade date','FoMo','Traded','Gap','Result',isNote?'Trade size':'Daily volume','Data quality'])
    add(head,'th',title).scope='col';
  const body=table.createTBody();
  for(const r of rows){
    const tr=body.insertRow(),gap=100*(r.price/r.market-1);
    const pass=Math.abs(gap)<=priceLimits[key][1];
    link(tr.insertCell(),r.name,r.url);
    tr.insertCell().textContent=r.day+(r.time?' · '+r.time+' CET':'');
    tr.insertCell().textContent=r.price.toFixed(4);
    tr.insertCell().textContent=r.market.toFixed(2);
    tr.insertCell().textContent=signedGap(gap);
    add(tr.insertCell(),'span',pass?'Within tolerance':'Review','badge '+(pass?'pass':'breach'));
    tr.insertCell().textContent=r.volume.toLocaleString('en-US');
    const q=tr.insertCell();q.className='quality';
    if(!current(r))add(q,'strong','Historical · ');
    add(q,'span',r.quality);
  }
  if(!rows.length)add(section,'p','No verified trades available.');
  add(section,'p',isNote?
    'Last sales compared with an earlier Milan stock trade. Both certificates use the same March 2027 first call and 95% trigger. US share volatility is a proxy. No issuer spread, FX adjustment or dividends.':
    'Listed DJX trades test a 30-stock price-weighted basket. The model adjusts 60-session correlations using DIA options. End-of-day inputs may differ from the trade time. These are not quotes for a custom two-stock basket.');
  add(section,'small','Gap is relative to the last trade. No synchronized target bid and ask were verified. Historical rows are excluded from current coverage.');
  const details=add(section,'details','');
  add(details,'summary','Independent inputs and simulation error');
  for(const r of rows){
    const p=add(details,'p','');
    link(p,r.name,r.inputUrl);
    p.append(' · '+r.inputs+' · Monte Carlo standard error '+r.se.toFixed(4));
  }
  if(isNote){
    link(details,'Issuer terms','https://www.onemarkets.it/content/onemarkets-relaunch-it/it/productpage.html/IT0005742439');
    details.append(' · ');link(details,'12-month Euribor','https://www.euribor-rates.eu/en/current-euribor-rates/4/euribor-rate-12-months/');
  }else{
    link(details,'Dow close','https://fred.stlouisfed.org/series/DJIA');
    details.append(' · ');link(details,'DIA','https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-dow-jones-industrial-average-etf-trust-dia');
  }
}
function showSession(key,rows,day,failed){
 const target=$('comparison');
 const raw=rows?.[key];
 const usable=raw&&raw.date===day&&raw.kind===key;
 function show(archive){
   if(archive)displayCheck(key);
   else if(key==='basket'||key==='autocallable')tradedPanel(target,key,usable?raw.tradeStudy:null,failed);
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
  const fillCells=(tr,x)=>{
    const q=x.fillReplay;
    for(const v of [q?.model,q?.market])tr.insertCell().textContent=Number.isFinite(v)?v.toFixed(5):'—';
    const gap=q?.market>0 && Number.isFinite(q.model)?100*(q.model/q.market-1):null;
    const td=tr.insertCell();
    td.textContent=signedGap(gap);
    if(gap!=null&&Math.abs(gap)>priceLimits.digital[1]+1e-9)td.className='breach';
    tr.insertCell().textContent=q?q.count+' / '+x.total:'—';
  };
  const smileCells=(tr,x)=>{
    const val=tr.insertCell();
    const diff=tr.insertCell();
    if(!Number.isFinite(x.smile)){val.textContent='—';diff.textContent='—';return}
    linked(val,x.smile.toFixed(5),x.smileSource);
    val.title='SPXW reference '+x.smileDate+' · SPX open '+x.openingSpot+' · VIX1D '+(x.priorVix??'—')+' → '+x.openingVix;
    const gap=x.market>0?100*(x.smile/x.market-1):null;
    diff.textContent=signedGap(gap);
    if(gap!=null&&Math.abs(gap)>priceLimits.digital[1]+1e-9)diff.className='breach';
  };
  const draw=(rows,title,note)=>{
    add(group,'div',title).className='eyebrow';
    const wrap=add(group,'div','');
    wrap.className='priceScroll';wrap.tabIndex=0;
    const table=add(wrap,'table','');
    table.setAttribute('aria-label',title);
    const head=table.createTHead().insertRow();
    const binary=key==='digital';
    const columns=binary?['Instrument','SPX smile','Model gap','Replication','Trade VWAP','Rep. gap','Bid / ask','Rep. spread','Rep. mid gap','Rep. result','Data quality']:['Instrument','Estimate','Last trade','Trade gap','Bid / ask','Spread','Mid gap','Result','Data quality'];
    for(const label of columns)add(head,'th',label).scope='col';
    const body=table.createTBody();
    const fmt=n=>n.toFixed(n<1?5:3);
    for(const row of rows){
      const a=assessPrice(key,row);
      const tr=body.insertRow();
      linked(tr.insertCell(),row.name,row.url);
      if(binary)smileCells(tr,row);
      tr.insertCell().textContent=fmt(row.price);
      tr.insertCell().textContent=a.tradeGap==null?'—':fmt(row.market);
      const diff=tr.insertCell();
      diff.textContent=signedGap(a.tradeGap);
      if(a.tradeFlag){diff.className='breach';diff.textContent+=' · Review'}
      linked(tr.insertCell(),a.book?fmt(row.bid)+' / '+fmt(row.ask):'—',row.bookSource);
      tr.insertCell().textContent=a.prior?'Earlier · '+a.position:a.position;
      tr.insertCell().textContent=signedGap(a.midGap);
      const daily=['american','european'].includes(key);
      add(tr.insertCell(),'span',daily?'Daily only · '+a.result:a.result).className='badge '+a.tone;
      tr.insertCell().textContent=a.quality+(row.quality&&row.quality!=='Trade'?' · '+row.quality:'');
    }
    add(group,'small',note);
    for(const row of rows)if(row.measure==='VWAP'){
      const line=add(group,'p',row.name+' · '+row.matched+'/'+row.total+' trades matched · '+row.inside+' inside synthetic spread · ');
      linked(line,'Lower leg',row.legs?.[0]);line.append(' · ');linked(line,'Upper leg',row.legs?.[1]);
    }
  };
  add(group,'h2',card.opening?'SPX binary ranges · '+card.date:'Contract checks');
  add(group,'p',limitText(key)).className='checkLimits';
  if(card.opening){
    add(group,'p','Trade-time replay · '+card.note);
    add(group,'small','USD per $1 payout · 09:30–10:00 ET · Trade-time VWAP uses fills with an SPX observation. Opening and replication gaps use only fills with both threshold quotes. The two samples can differ.');
    const wrap=add(group,'div','');
    wrap.className='priceScroll';wrap.tabIndex=0;
    const table=add(wrap,'table','');
    table.setAttribute('aria-label','SPX opening comparisons');
    const head=table.createTHead().insertRow();
    for(const title of ['SPX range','Data quality','Trade-time model','Trade-time VWAP','Fill gap','Priced / total','Opening model','Open gap','09:30 replication','Weighted replication','Rep. gap','Trade VWAP','Target bid / ask','Rep. vs spread'])
      add(head,'th',title).scope='col';
    const body=table.createTBody();
    const fmt=x=>Number.isFinite(x)?x.toFixed(5):'—';
    for(const row of card.checks){
      const tr=body.insertRow(),a=assessPrice(key,row);
      linked(tr.insertCell(),row.interval,row.url);
      const quality=tr.insertCell();
      quality.style.textAlign='left';
      const complete=row.matched&&row.total===row.matched&&row.observed===row.matched&&row.fillReplay?.count===row.total;
      const label=!row.matched?row.issue:!complete?'Partial coverage':row.smileIssue?'Replication only':a.wide?'Wide spread':'Full coverage';
      add(quality,'span',label).className='badge '+(complete&&!a.wide&&!row.smileIssue?'pass':'review');
      quality.append(document.createElement('br'));
      add(quality,'small',row.smileIssue||'Prior smile · '+row.smileDate);
      if(row.total!=null){
        quality.append(document.createElement('br'));
        add(quality,'small',row.matched+'/'+row.total+' trades matched · '+row.observed+' with target quotes'+(a.wide&&label!=='Wide spread'?' · Wide':''));
      }
      if(row.fillReplay){
        quality.append(document.createElement('br'));
        add(quality,'small',row.fillReplay.count+' priced · '+row.fillReplay.opens+' at opening spot');
      }
      fillCells(tr,row);
      smileCells(tr,row);
      tr.insertCell().textContent=fmt(row.openReplication);
      tr.insertCell().textContent=fmt(row.price);
      const gap=tr.insertCell();
      gap.textContent=signedGap(a.tradeGap);
      if(a.tradeFlag)gap.className='breach';
      tr.insertCell().textContent=fmt(row.market);
      linked(tr.insertCell(),a.book?fmt(row.bid)+' / '+fmt(row.ask):'—',row.bookSource);
      tr.insertCell().textContent=a.position;
    }
    add(group,'p','SPX updates at the prior completed minute. First-minute fills use the opening index. The smile uses opening volatility and the exact time left to expiry.');
    add(group,'p',card.checkNote);
    const details=add(group,'details','');
    add(details,'summary','Inputs and market sources');
    for(const item of card.inputs)add(details,'p',item);
    for(const [name,url] of Object.entries(card.sources)){
      linked(details,name,url);details.append(' · ');
    }
    for(const row of card.checks){
      const line=add(details,'p',row.name+' · ');
      linked(line,'Trades',row.url);
      if(row.legs)for(const [i,url] of row.legs.entries()){
        line.append(' · ');linked(line,i?'Upper threshold':'Lower threshold',url);
      }
    }
  }else{
  if(key==='digital')add(group,'p','Opening reference · trade-time results are in the historical replay. USD per $1. The prior SPXW smile is centred at the new forward and scaled by the VIX1D open / prior close ratio. Replication uses independent threshold quotes before each fill. Gaps compare both with matched trades from 09:30–10:00 ET. A dash means inputs were missing or strikes fell outside the fit.');
  const fresh=Array.isArray(card.checks)?card.checks.filter(r=>r&&Number.isFinite(r.price)&&r.price>=0).slice(0,2):[];
  if(fresh.length)draw(fresh,'Snapshot · '+card.date,card.checkNote||(key==='asian'?'Target quotes are excluded. Strike mismatch remains.':'Trades may predate closing inputs. Both target sides are held out.'));
  if(fresh.length<2)draw(saved.rows,'Historical examples · December 2026 · fixed inputs',saved.note);
  }
  if(key==='digital'){
    const study=add(group,'details','');
    add(study,'summary','Risk-neutral density · quadratic vs two-lognormal');
    add(study,'p','Both use prior-session SPXW prices, opening VIX1D scaling, sticky strike and historical variance decay. The mixture estimates the probability between the two strikes. It remains experimental. Kalshi trades and quotes are used only for comparison.');
    function densityTable(title,items){
      add(study,'div',title).className='eyebrow';
      const data=items.filter(({row})=>row.fillReplay?.market>0&&Number.isFinite(row.fillReplay.density?.model));
      if(data.length<items.length)add(study,'p','Some rows unavailable due to missing inputs or failed pricing checks.');
      if(!data.length)return;
      const wrap=add(study,'div','');wrap.className='priceScroll';wrap.tabIndex=0;
      const table=add(wrap,'table','');table.setAttribute('aria-label',title);
      const head=table.createTHead().insertRow();
      for(const label of ['Date · SPX range','VWAP','Quadratic','Mixture','Gap to VWAP','Quoted fills','Mixture on quoted fills','Prior bid–ask','Position'])
        add(head,'th',label).scope='col';
      const body=table.createTBody();
      for(const {day,row} of data){
        const q=row.fillReplay,d=q.density,tr=body.insertRow();
        linked(tr.insertCell(),day+' · '+(row.interval||row.ticker),row.url||row.source);
        for(const v of [q.market,q.dynamics.strikeProfile,d.model])tr.insertCell().textContent=v.toFixed(5);
        const gap=100*(d.model/q.market-1),cell=tr.insertCell();
        cell.textContent=signedGap(gap);
        if(Math.abs(gap)>priceLimits.digital[1])cell.className='breach';
        tr.insertCell().textContent=(d.quoted||0)+' / '+q.count;
        tr.insertCell().textContent=d.quoted?d.quotedModel.toFixed(5):'—';
        tr.insertCell().textContent=d.quoted?d.bid.toFixed(5)+'–'+d.ask.toFixed(5):'—';
        tr.insertCell().textContent=!d.quoted?'Unavailable':d.quotedModel<d.bid?'Below':d.quotedModel>d.ask?'Above':'Inside';
      }
    }
    if(card.opening)densityTable('Daily density replay',card.checks.map(row=>({day:card.date,row})));
    densityTable('Risk-neutral density replay · December 2026',saved.history.slice(-5).flatMap(d=>d.rows.map(row=>({day:d.day,row}))));
    add(study,'small','USD per $1, weighted by contracts. The spread check uses only fills with both sides from the preceding completed minute. Quotes can be stale. Dec 30 uses archived opening inputs.');
    const panel=add(group,'details','');
    add(panel,'summary','Volatility decay · sticky strike vs sticky delta');
    add(panel,'p','Each method starts from the same opening SPXW smile. Sticky strike keeps volatility at each strike. Sticky delta follows the same Black forward delta. Linear variance follows time remaining. The historical curve uses the preceding eight complete full sessions, scaled to session length.');
    function dynamicsTable(title,items){
      add(panel,'div',title).className='eyebrow';
      const keys=['strikeLinear','deltaLinear','strikeProfile','deltaProfile'];
      const data=items.filter(({row})=>row.fillReplay?.market>0&&keys.every(k=>Number.isFinite(row.fillReplay.dynamics?.[k])));
      if(!data.length){add(panel,'p','No complete four-method sample for this date.');return}
      const wrap=add(panel,'div','');wrap.className='priceScroll';wrap.tabIndex=0;
      const table=add(wrap,'table','');table.setAttribute('aria-label',title);
      const head=table.createTHead().insertRow();
      for(const label of ['Date · SPX range','Fills','VWAP','Strike · linear','Delta · linear','Strike · historical','Delta · historical','Variance used by 10:00'])
        add(head,'th',label).scope='col';
      const body=table.createTBody(), errors=[0,0,0,0];
      for(const {day,row} of data){
        const q=row.fillReplay,d=q.dynamics,tr=body.insertRow();
        linked(tr.insertCell(),day+' · '+(row.interval||row.ticker),row.url||row.source);
        tr.insertCell().textContent=q.count+' / '+row.total;
        tr.insertCell().textContent=q.market.toFixed(5);
        keys.forEach((k,i)=>{
          const gap=100*(d[k]/q.market-1),cell=tr.insertCell();
          errors[i]+=Math.abs(gap);
          cell.textContent=d[k].toFixed(5)+' ('+signedGap(gap)+')';
          if(Math.abs(gap)>priceLimits.digital[1])cell.className='breach';
        });
        const used=tr.insertCell();
        used.textContent=(100*d.first30).toFixed(1)+'%';
        used.title=d.dates.join(', ');
      }
      const foot=table.createTFoot().insertRow();
      const label=foot.insertCell();label.colSpan=3;label.textContent='Mean absolute percentage error';
      for(const v of errors)foot.insertCell().textContent=(v/data.length).toFixed(2)+'%';
      foot.insertCell();
    }
    if(card.opening)dynamicsTable('Daily comparison',card.checks.map(row=>({day:card.date,row})));
    dynamicsTable('Five-session study · December 2026',saved.history.slice(-5).flatMap(d=>d.rows.map(row=>({day:d.day,row}))));
    add(panel,'small','USD per $1. Each row uses identical fills and size weights. Brackets show the signed gap to VWAP. The variance curve is a historical estimate. Dec 30 uses archived opening inputs.');
  }
  if((key==='american'||key==='european')&&typeof vanillaHistory!=='undefined'){
    const us=key==='american';
    function timedPanel(title,days){
      add(group,'div',title).className='eyebrow';
      add(group,'p',us?'SPY · Each execution uses its reported spot and two earlier quotes up to 60 seconds old. Both target sides excluded. Same side means calls priced from calls or puts from puts. For opposite-side quotes, the model adjusts IV using the median call minus put IV at independent strikes over the prior 30 minutes. Unadjusted fills remain in the totals and need review. Volume-weighted matched sample from up to 25 recent prints per side, regular stock hours only.':'NIFTY 25,250 · 25 Jan 2027 · Daily last sales only. NSE files omit execution times. These gaps cannot validate trade-time pricing.');
      const wrap=add(group,'div','');wrap.className='priceScroll';wrap.tabIndex=0;
      const tbl=add(wrap,'table',''),head=tbl.createTHead().insertRow();
      for(const h of ['Session','Contract','Model',us?'Trade VWAP':'Daily last','Gap',...(us?['Within 1.5%','Same side passes','Cross-side passes','Adjusted / unadjusted','Inside spread','Latest fill ET','Peer age at latest fill']:['Timing'])])add(head,'th',h);
      const body=tbl.createTBody();
      for(const d of days){
        const rows=d[key];
        if(!rows.length){
          const tr=body.insertRow();tr.insertCell().textContent=d.day;
          const cell=tr.insertCell();cell.colSpan=head.cells.length-1;
          cell.textContent='No matched executions available';continue;
        }
        for(const r of rows){
          const tr=body.insertRow(),p=us?r.weighted:r.price,m=us?r.vwap:r.market;
          tr.insertCell().textContent=d.day;
          linked(tr.insertCell(),us?'SPY '+r.k+' '+r.side+' · '+r.expiry:r.name,r.url);
          tr.insertCell().textContent=p.toFixed(3);tr.insertCell().textContent=m.toFixed(3);
          const gap=100*(p/m-1),cell=tr.insertCell();cell.textContent=signedGap(gap);
          if(Math.abs(gap)>priceLimits[key][1])cell.className='breach';
          if(us){
            for(const [n,m] of [[r.passed,r.total],[r.samePassed,r.sameSide],[r.passed-r.samePassed,r.total-r.sameSide]])tr.insertCell().textContent=m?n+' / '+m:'—';
            const basis=tr.insertCell();
            basis.textContent=Number.isInteger(r.paired)?r.paired+' / '+r.unadjusted:'Unknown';
            if(r.unadjusted||r.paired==null)basis.className='breach';
            tr.insertCell().textContent=r.inside+' / '+r.total;
            tr.insertCell().textContent=r.clock;
            tr.insertCell().textContent=r.peers.map(v=>v.k+v.side+' '+v.lag.toFixed(2)+'s').join(' · ');
          }else tr.insertCell().textContent='Unverified';
        }
      }
    }
    if(us&&card.fills?.length)timedPanel('Snapshot · execution replay',[{day:card.date,american:card.fills}]);
    timedPanel('Five sessions · December 2026 · fixed contracts',vanillaHistory);
    if(us)add(group,'small','SPY 736 · 29 Jan 2027. Prior Treasury curve, zero dividend assumption. ChartExchange free history excluded Dec 23 and 30. Averages can hide individual misses.');
  }
  if(saved.history){
    const history=add(group,'details','');
    add(history,'summary','Seven-session replay · 21–30 Dec 2026');
    const binary=key==='digital';
    add(history,'p',binary?'Fixed SPX ranges. Trade-time prices use completed Sina SPX minutes or the opening index for first-minute fills. Dec 30 uses archived opening inputs. Matched counts require both threshold quotes in the preceding completed minute. Coverage counts trades inside the synthetic bid–ask interval.':'Fixed NIFTY 25,400 strike, 25 January 2027 expiry. Both sides are held out. The desk above may select a different strike.');
    const scroll=add(history,'div','');
    scroll.className='priceScroll';scroll.tabIndex=0;
    const table=add(scroll,'table','');
    const head=table.createTHead().insertRow();
    const columns=binary?['Date','Contract','Trade-time model','Trade-time VWAP','Fill gap','Priced / total','Opening model','Open gap','Replication','Matched VWAP','Rep. gap']:['Date','Contract','Estimate','Last trade','Trade gap'];
    if(binary)columns.push('Matched / total','Inside / matched','Threshold quotes');
    for(const label of columns)add(head,'th',label).scope='col';
    const body=table.createTBody();
    for(const day of saved.history.slice().reverse())for(const x of day.rows){
      const tr=body.insertRow();
      tr.insertCell().textContent=day.day;
      linked(tr.insertCell(),x.name||x.ticker,x.url||x.source);
      if(binary){fillCells(tr,x);smileCells(tr,x);}
      for(const n of [x.price,x.market])tr.insertCell().textContent=Number.isFinite(n)?n.toFixed(binary?5:2):'—';
      const gap=x.market>0?100*(x.price/x.market-1):null;
      const diff=tr.insertCell();
      diff.textContent=signedGap(gap);
      if(gap!=null&&Math.abs(gap)>priceLimits[key][1]+1e-9)diff.className='breach';
      if(binary){
        tr.insertCell().textContent=x.matched+' / '+x.total;
        tr.insertCell().textContent=x.matched?x.inside+' / '+x.matched:'—';
        const sources=tr.insertCell();
        linked(sources,'Lower',x.legs[0]);sources.append(' · ');linked(sources,'Upper',x.legs[1]);
      }
    }
  }
  const help=add(group,'details','');
  add(help,'summary','How to read these checks');
  if(card.opening)add(help,'p','Full coverage means every recorded trade had both threshold quotes and a target bid and ask. A wide spread has a half-width above 3% of midpoint. Dashes indicate missing data. Price gaps compare estimates with trades, and the spread check compares replication with the weighted target quotes.');
  else add(help,'p','Signed gaps use the reference as denominator. The result uses a matched midpoint where available. VWAP means volume-weighted average price. A partial target book cannot supply a matched midpoint. With no matched quote it uses the displayed trade or mark. Trade gaps above tolerance are highlighted separately. Earlier quotes are informational only.');
  add(help,'p','Market consistent requires a direct, aligned quote with the model inside the spread. Wide means the half-spread exceeds the product tolerance. EOD quotes lack confirmed execution-time alignment. Benchmarks cannot validate a different payoff. These examples do not follow ticket edits.');
  target.append(group);
}

// Frozen contract replay
const datedChecks = {
  "european": {
    "note": "30 Dec \u00b7 NIFTY points \u00b7 25 Jan expiry. Peer last prices at strikes 25,350 and 25,450. Assumed INR rate 6%. Trade times are unavailable.",
    "rows": [
      {
        "name": "NIFTY27JAN25400CE",
        "price": 257.42371975653987,
        "market": 255.45,
        "quality": "Trade",
        "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261230_F_0000.csv.zip",
        "peerStrikes": [
          25350.0,
          25450.0
        ]
      },
      {
        "name": "NIFTY27JAN25400PE",
        "price": 431.04871975653987,
        "market": 429.0,
        "quality": "Trade",
        "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261230_F_0000.csv.zip",
        "peerStrikes": [
          25350.0,
          25450.0
        ]
      }
    ],
    "history": [
      {
        "day": "2026-12-21",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 611.6523769949745,
            "market": 615.1,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261221_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 262.9023769949745,
            "market": 265.0,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261221_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-22",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 539.9720847556564,
            "market": 532.55,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261222_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 281.4220847556571,
            "market": 280.75,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261222_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-23",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 544.5577809336064,
            "market": 544.05,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261223_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 263.35778093361114,
            "market": 264.7,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261223_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-24",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 364.9856748111124,
            "market": 365.35,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261224_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 358.2356748111142,
            "market": 359.5,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261224_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-28",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 405.79244281555475,
            "market": 405.7,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261228_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 287.2174428155522,
            "market": 288.5,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261228_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-29",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 344.1896873599453,
            "market": 345.0,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 327.03968735994385,
            "market": 330.0,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
      },
      {
        "day": "2026-12-30",
        "rows": [
          {
            "name": "NIFTY27JAN25400CE",
            "price": 257.42371975653987,
            "market": 255.45,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261230_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          },
          {
            "name": "NIFTY27JAN25400PE",
            "price": 431.04871975653987,
            "market": 429.0,
            "quality": "Trade",
            "url": "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_20261230_F_0000.csv.zip",
            "peerStrikes": [
              25350.0,
              25450.0
            ]
          }
        ]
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
    "note": "30 Dec \u00b7 USD per $1 range. Each trade from 09:30 to 10:00 ET uses two independent threshold books from the last completed minute. Both averages use matched trade sizes. The synthetic interval excludes fees and is not the target book.",
    "rows": [
      {
        "name": "KXINX-26DEC30H1600-B7387",
        "price": 0.388780487804878,
        "market": 0.3792682926829269,
        "quality": "Replication",
        "url": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC30H1600-B7387&limit=1000",
        "total": 6,
        "matched": 4,
        "inside": 4,
        "low": 0.36439024390243907,
        "high": 0.413170731707317,
        "legs": [
          "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7374.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
          "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7399.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1"
        ],
        "measure": "VWAP",
        "bid": 0.36634146341463414,
        "ask": 0.3792682926829269,
        "timing": "Weighted minutes",
        "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC30H1600-B7387/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
        "smile": 0.29643793243583383,
        "smileDate": "2026-12-29",
        "smileSource": "https://chartexchange.com/symbol/opra-spxw20261230c7395/historical/",
        "openingSpot": 7397.32,
        "openingVix": 7.61,
        "priorVix": 10.46,
        "smileCount": 8
      },
      {
        "name": "KXINX-26DEC30H1600-B7412",
        "price": 0.34137767584097856,
        "market": 0.3438379204892966,
        "quality": "Replication",
        "url": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC30H1600-B7412&limit=1000",
        "total": 12,
        "matched": 12,
        "inside": 11,
        "low": 0.31934556574923545,
        "high": 0.36340978593272166,
        "legs": [
          "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7399.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
          "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7424.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1"
        ],
        "measure": "VWAP",
        "bid": 0.33228134556574923,
        "ask": 0.35604892966360857,
        "timing": "Weighted minutes",
        "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC30H1600-B7412/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
        "smile": 0.3118830655311135,
        "smileDate": "2026-12-29",
        "smileSource": "https://chartexchange.com/symbol/opra-spxw20261230c7395/historical/",
        "openingSpot": 7397.32,
        "openingVix": 7.61,
        "priorVix": 10.46,
        "smileCount": 8
      }
    ],
    "history": [
      {
        "day": "2026-12-21",
        "rows": [
          {
            "total": 0,
            "matched": 0,
            "inside": 0,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC21H1600-B7387/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1",
            "ticker": "KXINX-26DEC21H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC21H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC21H1600-T7374.9999/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC21H1600-T7399.9999/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1"
            ]
          },
          {
            "total": 1,
            "matched": 0,
            "inside": 0,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC21H1600-B7412/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1",
            "ticker": "KXINX-26DEC21H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC21H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC21H1600-T7399.9999/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC21H1600-T7424.9999/candlesticks?start_ts=1797861600&end_ts=1797865200&period_interval=1"
            ]
          }
        ]
      },
      {
        "day": "2026-12-22",
        "rows": [
          {
            "total": 0,
            "matched": 0,
            "inside": 0,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC22H1600-B7387/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1",
            "ticker": "KXINX-26DEC22H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC22H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC22H1600-T7374.9999/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC22H1600-T7399.9999/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1"
            ]
          },
          {
            "total": 1,
            "matched": 0,
            "inside": 0,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC22H1600-B7412/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1",
            "ticker": "KXINX-26DEC22H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC22H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC22H1600-T7399.9999/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC22H1600-T7424.9999/candlesticks?start_ts=1797948000&end_ts=1797951600&period_interval=1"
            ]
          }
        ]
      },
      {
        "day": "2026-12-23",
        "rows": [
          {
            "total": 3,
            "matched": 3,
            "inside": 3,
            "price": 0.06150660264105642,
            "market": 0.08200480192076831,
            "low": 0.03500600240096038,
            "high": 0.08800720288115246,
            "bid": 0.05500600240096039,
            "ask": 0.08200480192076831,
            "observed": 3,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC23H1600-B7387/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1",
            "ticker": "KXINX-26DEC23H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC23H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC23H1600-T7374.9999/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC23H1600-T7399.9999/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1"
            ],
            "fillReplay": {
              "count": 3,
              "opens": 0,
              "model": 0.08710652621788409,
              "market": 0.08200480192076831,
              "matchedModel": 0.08710652621788409,
              "dynamics": {
                "strikeLinear": 0.08370607974144234,
                "deltaLinear": 0.08710583661125942,
                "strikeProfile": 0.08161230808306731,
                "deltaProfile": 0.08452236217394496,
                "dates": [
                  "2026-12-11",
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22"
                ],
                "first30": 0.19261176959852322
              },
              "density": {
                "model": 0.08117447621309917,
                "quoted": 3,
                "quotedModel": 0.08117447621309917,
                "bid": 0.05500600240096039,
                "ask": 0.08200480192076831
              }
            },
            "priorVix": 13.03,
            "smileCount": 11,
            "smile": 0.06315717544980796,
            "smileDate": "2026-12-22",
            "smileForward": 7317.084191724869,
            "openingSpot": 7316.93,
            "openingVix": 11.16,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261223c7320/historical/"
          },
          {
            "total": 1,
            "matched": 0,
            "inside": 0,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC23H1600-B7412/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1",
            "ticker": "KXINX-26DEC23H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC23H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC23H1600-T7399.9999/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC23H1600-T7424.9999/candlesticks?start_ts=1798034400&end_ts=1798038000&period_interval=1"
            ],
            "fillReplay": {
              "count": 1,
              "opens": 0,
              "model": 0.02356348279844292,
              "market": 0.03,
              "dynamics": {
                "strikeLinear": 0.02349887129531049,
                "deltaLinear": 0.02356343036406613,
                "strikeProfile": 0.022246886192321562,
                "deltaProfile": 0.022177095024173622,
                "dates": [
                  "2026-12-11",
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22"
                ],
                "first30": 0.19261176959852322
              },
              "density": {
                "model": 0.021241221274461066,
                "quoted": 1,
                "quotedModel": 0.021241221274461066,
                "bid": 0.02,
                "ask": 0.03
              }
            },
            "priorVix": 13.03,
            "smileCount": 11,
            "smile": 0.020980838716073792,
            "smileDate": "2026-12-22",
            "smileForward": 7317.084191724869,
            "openingSpot": 7316.93,
            "openingVix": 11.16,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261223c7320/historical/"
          }
        ]
      },
      {
        "day": "2026-12-24",
        "rows": [
          {
            "total": 8,
            "matched": 7,
            "inside": 7,
            "price": 0.34695121951219515,
            "market": 0.33420731707317064,
            "low": 0.30835365853658536,
            "high": 0.38554878048780483,
            "bid": 0.333780487804878,
            "ask": 0.37097560975609756,
            "observed": 7,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC24H1300-B7387/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1",
            "ticker": "KXINX-26DEC24H1300-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC24H1300-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC24H1300-T7374.9999/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC24H1300-T7399.9999/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1"
            ],
            "fillReplay": {
              "count": 8,
              "opens": 2,
              "model": 0.23792290941474717,
              "market": 0.2588581314878893,
              "matchedModel": 0.2940541636551738,
              "dynamics": {
                "strikeLinear": 0.25141371869802975,
                "deltaLinear": 0.23792374697649682,
                "strikeProfile": 0.24989031380966376,
                "deltaProfile": 0.23625468670050617,
                "dates": [
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23"
                ],
                "first30": 0.3921061111766375
              },
              "density": {
                "model": 0.2533936190331274,
                "quoted": 8,
                "quotedModel": 0.2533936190331274,
                "bid": 0.2542906574394464,
                "ask": 0.2926989619377162
              }
            },
            "priorVix": 12.42,
            "smileCount": 8,
            "smile": 0.33367693859477293,
            "smileDate": "2026-12-23",
            "smileForward": 7396.433927096024,
            "openingSpot": 7396.35,
            "openingVix": 9.75,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261224c7380/historical/"
          },
          {
            "total": 8,
            "matched": 7,
            "inside": 7,
            "price": 0.43317901234567907,
            "market": 0.4430246913580247,
            "low": 0.39845679012345686,
            "high": 0.4679012345679013,
            "bid": 0.4430246913580247,
            "ask": 0.47456790123456793,
            "observed": 7,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC24H1300-B7412/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1",
            "ticker": "KXINX-26DEC24H1300-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC24H1300-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC24H1300-T7399.9999/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC24H1300-T7424.9999/candlesticks?start_ts=1798120800&end_ts=1798124400&period_interval=1"
            ],
            "fillReplay": {
              "count": 8,
              "opens": 1,
              "model": 0.35755173330166257,
              "market": 0.4344245241257193,
              "matchedModel": 0.36137720339063706,
              "dynamics": {
                "strikeLinear": 0.37286022868640706,
                "deltaLinear": 0.35755364234011217,
                "strikeProfile": 0.4014531831053034,
                "deltaProfile": 0.3886244149736061,
                "dates": [
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23"
                ],
                "first30": 0.3921061111766375
              },
              "density": {
                "model": 0.4065020564327693,
                "quoted": 8,
                "quotedModel": 0.4065020564327693,
                "bid": 0.43338866755201416,
                "ask": 0.46580787959274017
              }
            },
            "priorVix": 12.42,
            "smileCount": 8,
            "smile": 0.32414484104780056,
            "smileDate": "2026-12-23",
            "smileForward": 7396.433927096024,
            "openingSpot": 7396.35,
            "openingVix": 9.75,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261224c7380/historical/"
          }
        ]
      },
      {
        "day": "2026-12-28",
        "rows": [
          {
            "total": 5,
            "matched": 5,
            "inside": 5,
            "price": 0.2751879010082493,
            "market": 0.29166819431714025,
            "low": 0.25,
            "high": 0.3003758020164986,
            "bid": 0.2735838680109991,
            "ask": 0.28679193400549957,
            "observed": 5,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC28H1600-B7387/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1",
            "ticker": "KXINX-26DEC28H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC28H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC28H1600-T7374.9999/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC28H1600-T7399.9999/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1"
            ],
            "fillReplay": {
              "count": 5,
              "opens": 0,
              "model": 0.2757912867623208,
              "market": 0.29166819431714025,
              "matchedModel": 0.2757912867623208,
              "dynamics": {
                "strikeLinear": 0.27530367133114736,
                "deltaLinear": 0.27579138112214213,
                "strikeProfile": 0.28373207118129773,
                "deltaProfile": 0.28683615357075665,
                "dates": [
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23"
                ],
                "first30": 0.23889527252112686
              },
              "density": {
                "model": 0.28777983353067477,
                "quoted": 5,
                "quotedModel": 0.28777983353067477,
                "bid": 0.2735838680109991,
                "ask": 0.28679193400549957
              }
            },
            "priorVix": 11.19,
            "smileCount": 8,
            "smile": 0.2723976383693514,
            "smileDate": "2026-12-24",
            "smileForward": 7395.1558369159475,
            "openingSpot": 7395,
            "openingVix": 9.78,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261228c7430/historical/"
          },
          {
            "total": 4,
            "matched": 4,
            "inside": 4,
            "price": 0.2546428571428571,
            "market": 0.25999999999999995,
            "low": 0.22642857142857142,
            "high": 0.28285714285714286,
            "bid": 0.2557142857142857,
            "ask": 0.27,
            "observed": 4,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC28H1600-B7412/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1",
            "ticker": "KXINX-26DEC28H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC28H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC28H1600-T7399.9999/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC28H1600-T7424.9999/candlesticks?start_ts=1798466400&end_ts=1798470000&period_interval=1"
            ],
            "fillReplay": {
              "count": 4,
              "opens": 1,
              "model": 0.2512703192943589,
              "market": 0.25999999999999995,
              "matchedModel": 0.2512703192943589,
              "dynamics": {
                "strikeLinear": 0.25481236723152056,
                "deltaLinear": 0.25126894390104465,
                "strikeProfile": 0.25911178547894437,
                "deltaProfile": 0.2566645486146989,
                "dates": [
                  "2026-12-14",
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23"
                ],
                "first30": 0.23889527252112686
              },
              "density": {
                "model": 0.2612436503477987,
                "quoted": 4,
                "quotedModel": 0.2612436503477987,
                "bid": 0.2557142857142857,
                "ask": 0.27
              }
            },
            "priorVix": 11.19,
            "smileCount": 8,
            "smile": 0.26882886615538254,
            "smileDate": "2026-12-24",
            "smileForward": 7395.1558369159475,
            "openingSpot": 7395,
            "openingVix": 9.78,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261228c7430/historical/"
          }
        ]
      },
      {
        "day": "2026-12-29",
        "rows": [
          {
            "total": 2,
            "matched": 2,
            "inside": 2,
            "price": 0.2061538461538462,
            "market": 0.22923076923076927,
            "low": 0.1815384615384616,
            "high": 0.23076923076923084,
            "bid": 0.19,
            "ask": 0.22923076923076927,
            "observed": 2,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC29H1600-B7387/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1",
            "ticker": "KXINX-26DEC29H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC29H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC29H1600-T7374.9999/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC29H1600-T7399.9999/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1"
            ],
            "fillReplay": {
              "count": 2,
              "opens": 0,
              "model": 0.21075048811405683,
              "market": 0.22923076923076927,
              "matchedModel": 0.21075048811405683,
              "dynamics": {
                "strikeLinear": 0.21445195685903712,
                "deltaLinear": 0.2107517013092834,
                "strikeProfile": 0.2209177105632546,
                "deltaProfile": 0.21545234088540693,
                "dates": [
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23",
                  "2026-12-28"
                ],
                "first30": 0.24526197152281437
              },
              "density": {
                "model": 0.2208814754045876,
                "quoted": 2,
                "quotedModel": 0.2208814754045876,
                "bid": 0.19,
                "ask": 0.22923076923076927
              }
            },
            "priorVix": 10.33,
            "smileCount": 8,
            "smile": 0.2351822591998533,
            "smileDate": "2026-12-28",
            "smileForward": 7407.006086634332,
            "openingSpot": 7406.85,
            "openingVix": 7.71,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261229c7420/historical/"
          },
          {
            "total": 5,
            "matched": 5,
            "inside": 5,
            "price": 0.3648081734778982,
            "market": 0.35418682235196003,
            "low": 0.3370975813177648,
            "high": 0.3925187656380317,
            "observed": 1,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC29H1600-B7412/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1",
            "ticker": "KXINX-26DEC29H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC29H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC29H1600-T7399.9999/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC29H1600-T7424.9999/candlesticks?start_ts=1798552800&end_ts=1798556400&period_interval=1"
            ],
            "fillReplay": {
              "count": 5,
              "opens": 1,
              "model": 0.3144455536859519,
              "market": 0.35418682235196003,
              "matchedModel": 0.3144455536859519,
              "dynamics": {
                "strikeLinear": 0.31774814858384426,
                "deltaLinear": 0.3144459272731578,
                "strikeProfile": 0.328773892321525,
                "deltaProfile": 0.32646758000577947,
                "dates": [
                  "2026-12-15",
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23",
                  "2026-12-28"
                ],
                "first30": 0.24526197152281437
              },
              "density": {
                "model": 0.3282718703419638,
                "quoted": 1,
                "quotedModel": 0.3157191856010873,
                "bid": 0.32,
                "ask": 0.33
              }
            },
            "priorVix": 10.33,
            "smileCount": 8,
            "smile": 0.3179842715621384,
            "smileDate": "2026-12-28",
            "smileForward": 7407.006086634332,
            "openingSpot": 7406.85,
            "openingVix": 7.71,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261229c7420/historical/"
          }
        ]
      },
      {
        "day": "2026-12-30",
        "rows": [
          {
            "total": 6,
            "matched": 4,
            "inside": 4,
            "price": 0.388780487804878,
            "market": 0.3792682926829269,
            "low": 0.36439024390243907,
            "high": 0.413170731707317,
            "bid": 0.36634146341463414,
            "ask": 0.3792682926829269,
            "observed": 4,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC30H1600-B7387/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
            "ticker": "KXINX-26DEC30H1600-B7387",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC30H1600-B7387&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7374.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7399.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1"
            ],
            "fillReplay": {
              "count": 6,
              "opens": 0,
              "model": 0.3077539873443379,
              "market": 0.35155692127597304,
              "matchedModel": 0.31553071529367066,
              "dynamics": {
                "strikeLinear": 0.30588494966200547,
                "deltaLinear": 0.30775504604552156,
                "strikeProfile": 0.3226468020856881,
                "deltaProfile": 0.3263714956110523,
                "dates": [
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23",
                  "2026-12-28",
                  "2026-12-29"
                ],
                "first30": 0.24410028567404685
              },
              "density": {
                "model": 0.31312295304421267,
                "quoted": 4,
                "quotedModel": 0.32065236809814696,
                "bid": 0.36634146341463414,
                "ask": 0.3792682926829269
              }
            },
            "priorVix": 10.46,
            "smileCount": 8,
            "smile": 0.29643793243583383,
            "smileDate": "2026-12-29",
            "smileForward": 7397.4758858059595,
            "openingSpot": 7397.32,
            "openingVix": 7.61,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261230c7395/historical/"
          },
          {
            "total": 12,
            "matched": 12,
            "inside": 11,
            "price": 0.34137767584097856,
            "market": 0.3438379204892966,
            "low": 0.31934556574923545,
            "high": 0.36340978593272166,
            "bid": 0.33228134556574923,
            "ask": 0.35604892966360857,
            "observed": 12,
            "bookSource": "https://external-api-read.kalshi.com/trade-api/v2/series/KXINX/markets/KXINX-26DEC30H1600-B7412/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
            "ticker": "KXINX-26DEC30H1600-B7412",
            "source": "https://external-api-read.kalshi.com/trade-api/v2/markets/trades?ticker=KXINX-26DEC30H1600-B7412&limit=1000",
            "legs": [
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7399.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1",
              "https://external-api-read.kalshi.com/trade-api/v2/series/KXINXU/markets/KXINXU-26DEC30H1600-T7424.9999/candlesticks?start_ts=1798639200&end_ts=1798642800&period_interval=1"
            ],
            "fillReplay": {
              "count": 12,
              "opens": 0,
              "model": 0.3170002253046581,
              "market": 0.3438379204892966,
              "matchedModel": 0.3170002253046581,
              "dynamics": {
                "strikeLinear": 0.3161479894508674,
                "deltaLinear": 0.3169992384552269,
                "strikeProfile": 0.32950870663732124,
                "deltaProfile": 0.3333563151182529,
                "dates": [
                  "2026-12-16",
                  "2026-12-17",
                  "2026-12-18",
                  "2026-12-21",
                  "2026-12-22",
                  "2026-12-23",
                  "2026-12-28",
                  "2026-12-29"
                ],
                "first30": 0.24410028567404685
              },
              "density": {
                "model": 0.3418953042809735,
                "quoted": 12,
                "quotedModel": 0.34189530428097353,
                "bid": 0.33228134556574923,
                "ask": 0.35604892966360857
              }
            },
            "priorVix": 10.46,
            "smileCount": 8,
            "smile": 0.3118830655311135,
            "smileDate": "2026-12-29",
            "smileForward": 7397.4758858059595,
            "openingSpot": 7397.32,
            "openingVix": 7.61,
            "smileSource": "https://chartexchange.com/symbol/opra-spxw20261230c7395/historical/"
          }
        ]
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
