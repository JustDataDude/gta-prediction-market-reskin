const {test} = require('node:test');
const assert = require('node:assert/strict');
const {SettlementTracker} = require('./assets/vice-fx.js');
const trade = (ticker, closed, payout, cost=4) => ({ticker,closed,payout,cost});
test('missing bootstrap data does not turn historical trades into new wins',()=>{
  const t=new SettlementTracker();
  assert.deepEqual(t.update(undefined),[]);
  assert.deepEqual(t.update(null),[]);
  assert.deepEqual(t.update([trade('history','done',20)]),[]);
});
test('history is silent; an open trade closing produces one result only',()=>{
  const t=new SettlementTracker();
  assert.deepEqual(t.update([trade('old','done',8),trade('new',null,null)]),[]);
  assert.deepEqual(t.update([trade('new','done',7)]),[{ticker:'new',kind:'win',net:3}]);
  assert.deepEqual(t.update([]),[]);
  assert.deepEqual(t.update([trade('new','done',7)]),[]);
});
test('open price movements never celebrate and losses and break-even are honest',()=>{
  const t=new SettlementTracker();t.update([]);
  assert.deepEqual(t.update([trade('open',null,9)]),[]);
  assert.deepEqual(t.update([trade('loss','done',1),trade('flat','done',4)]),[
    {ticker:'loss',kind:'loss',net:-3},{ticker:'flat',kind:'even',net:0}]);
});
test('invalid settlement amounts wait until usable without consuming the event',()=>{
  const t=new SettlementTracker();t.update([]);
  for(const value of [null,undefined,'',NaN,Infinity,'bad']) assert.deepEqual(t.update([trade('late','done',value)]),[]);
  assert.deepEqual(t.update([trade('late','done','6.25','4.25')]),[{ticker:'late',kind:'win',net:2}]);
});
