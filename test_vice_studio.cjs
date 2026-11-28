const {test}=require('node:test');const assert=require('node:assert/strict');
const {prefs,receipt,nearest,compare,points}=require('./assets/vice-studio-core.js');
test('server history timestamps in Unix seconds become milliseconds',()=>{
  assert.equal(points([{time:1795700000,price:100}])[0].t,1795700000000);
});
test('invalid preferences fall back and layout ids are deduplicated',()=>{
  const p=prefs({theme:'bad',height:90000,order:['map','map','evil','chart'],volume:-5});
  assert.equal(p.theme,'midnight');assert.equal(p.height,520);assert.equal(p.volume,0);
  assert.deepEqual(p.order,['map','chart','metrics','markets','rules','wire','receipts','radio','playground']);
  assert.equal(prefs(null).height,290);
});
test('receipt derives net from total cost without deducting fees twice',()=>{
  assert.deepEqual(receipt({closed:'now',contracts:10,price:.4,fee:.2,cost:4.2,payout:10}),{entry:4,fee:.2,cost:4.2,payout:10,net:5.8,exit:1,kind:'win'});
  assert.equal(receipt({closed:null}),null);
  assert.equal(receipt({closed:'now',cost:null,payout:3}),null);
});
test('cursor uses nearest timestamp and comparison aligns common time range',()=>{
  const a=[{t:1000,price:100},{t:2000,price:110},{t:3000,price:120}];
  assert.equal(nearest(a,1800).price,110);
  const r=compare(a,[{t:2000,price:50},{t:3000,price:55}]);
  assert.equal(r.a[0].value,0);assert.equal(r.b[1].value,10);assert.equal(r.start,2000);
  assert.equal(compare(a,[{t:5000,price:4}]),null);
});
