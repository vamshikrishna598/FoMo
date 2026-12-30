// Run with node tests/product_limits.cjs. No DOM or package dependencies.
const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const code=fs.readFileSync(__dirname+'/../hosted/comparisons.js','utf8');
const {assessPrice,datedChecks,priceLimits}=vm.runInNewContext(code+'\n;({assessPrice,datedChecks,priceLimits})');
assert.equal(Object.keys(priceLimits).length,9);
for(const [k,[best,max]] of Object.entries(priceLimits)){
  const row={price:100+best,market:100,quality:'Trade'};
  assert.equal(assessPrice(k,row).band,'Within tolerance');
  assert.equal(assessPrice(k,{...row,price:100-max}).band,'Within tolerance');
  assert.equal(assessPrice(k,{...row,price:100-max-.001}).band,'Review');
  assert.equal(assessPrice(k,{...row,price:100}).band,'Excellent');
  for(const x of datedChecks[k].rows){
    const g=assessPrice(k,x);
    if(!x.market)assert.equal(g.result,'Unverified');
    console.log(k,x.name,x.price.toFixed(5),x.market,g.tradeGap?.toFixed(2),g.midGap?.toFixed(2),g.position,g.result,g.quality);
  }
}
const row={price:100,market:102,quality:'Trade',bid:99.5,ask:100.5,timing:'Close'};
const check=x=>assessPrice('european',{...row,...x});
assert.equal(check({}).result,'Market consistent');
assert(check({}).tradeFlag);
assert.equal(check({bid:103}).result,'Unverified');
assert.equal(check({ask:null}).result,'Unverified');
assert(check({bid:95,ask:105}).wide);
assert.notEqual(check({bid:95,ask:105}).result,'Market consistent');
assert.equal(check({timing:'Earlier by 60s'}).midGap,null);
assert.equal(check({price:100.8}).position,'Above ask');
assert.equal(check({price:99.3}).position,'Below bid');
assert.equal(check({quality:'Replication'}).result,'Benchmark · Excellent');
assert.equal(check({market:null}).result,'Unverified');
