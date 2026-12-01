import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import bot

class Rules(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,11,19,12,10,tzinfo=timezone.utc)
        self.m = dict(ticker='KXBTC15M-TEST', status='active', strike_type='greater_or_equal', floor_strike=63000,
                      open_time=(self.now-timedelta(minutes=10)).isoformat(), close_time=(self.now+timedelta(minutes=5)).isoformat())
        self.cfg = {'allocation': '.20', 'estimated_fee_rate': '.07'}
    def test_gap_and_time_boundaries(self):
        self.assertEqual(bot.signal(self.m,bot.D(63100),self.now),'yes')
        self.assertEqual(bot.signal(self.m,bot.D(62900),self.now),'no')
        self.assertIsNone(bot.signal(self.m,bot.D('63099.99'),self.now))
        late=dict(self.m, open_time=(self.now-timedelta(minutes=15)+timedelta(seconds=45)).isoformat(), close_time=(self.now+timedelta(seconds=45)).isoformat())
        self.assertEqual(bot.signal(late,bot.D(63030),self.now),'yes')
        self.assertIsNone(bot.signal(self.m,bot.D(63030),self.now))
        self.assertIsNone(bot.signal(self.m,bot.D(62950),self.now))
        self.assertIsNone(bot.signal(self.m,bot.D(63100),self.now-timedelta(seconds=1)))
        self.assertIsNone(bot.signal(self.m,bot.D(63100),self.now+timedelta(minutes=5)))
    def test_wrong_market(self):
        self.m['strike_type']='between'
        self.assertIsNone(bot.signal(self.m,bot.D(64000),self.now))
    def test_half_stop_waits_until_the_ticket_is_down(self):
        self.assertEqual(bot.half_contracts(1),1)
        self.assertEqual(bot.half_contracts(2),1)
        self.assertEqual(bot.half_contracts(5),2)
        self.assertFalse(bot.underwater(10,'0.80','8.12','0.07'))
        self.assertFalse(bot.underwater(10,'0.68','8.12','0.07'))
        self.assertTrue(bot.underwater(10,'0.55','8.12','0.07'))
        self.assertTrue(bot.underwater(10,'0.68','8.12','0.07','0.15'))
        remain_n,remain_cost,remain_fee,banked=bot.half_cut('10.00','0.20',4,2,'4.00')
        self.assertEqual((remain_n,remain_cost,remain_fee,banked),(2,bot.D('5.00'),bot.D('0.10'),bot.D('-1.00')))
    def test_fair_stake_holds_a_share_for_later_coins(self):
        self.assertEqual(bot.fair_stake('119', '.30', 9), bot.D('13.22'))
        self.assertEqual(bot.fair_stake('119', '.30', 3), bot.D('35.70'))
        self.assertEqual(bot.fair_stake('25', '.20', 1), bot.D('5.00'))
    def test_fee_budget(self):
        for cents in range(80,100):
            p=bot.D(cents)/100
            n=bot.quantity(bot.D(25),p,100,self.cfg)
            self.assertLessEqual(n*p+bot.fee(n,p,'.07'),bot.D(5))
            self.assertGreater((n+1)*p+bot.fee(n+1,p,'.07'),bot.D(5))
    def test_depth(self):
        self.assertEqual(bot.quantity(bot.D(25),bot.D('.80'),bot.D('2.9'),self.cfg),2)
    def test_wide_book_and_same_side_cap(self):
        tight={'orderbook_fp':{'no_dollars':[['.18','7']], 'yes_dollars':[['.80','2']]}}
        wide={'orderbook_fp':{'no_dollars':[['.30','7']], 'yes_dollars':[['.55','2']]}}
        self.assertEqual(bot.book_spread(tight,'yes'), bot.D('0.02'))
        self.assertFalse(bot.spread_wide(tight,'yes'))
        self.assertEqual(bot.book_spread(wide,'yes'), bot.D('0.15'))
        self.assertTrue(bot.spread_wide(wide,'yes'))
        self.assertEqual(bot.same_side_cap('50','40','10'), bot.D('50.00'))
        self.assertEqual(bot.same_side_cap('50','40','10')-bot.D('40'), bot.D('10.00'))
    def test_orderbook_complement(self):
        book={'orderbook_fp':{'no_dollars':[['.10','10'],['.18','7']], 'yes_dollars':[['.80','2']]}}
        self.assertEqual(bot.quote(book,'yes'),(bot.D('.82'),bot.D(7)))
        self.assertEqual(bot.quote(book,'no'),(bot.D('.20'),bot.D(2)))
        filled=bot.buy_fill(book,'yes',bot.D('10'),'.07')
        self.assertGreater(filled[1],7)
        self.assertGreater(filled[0],bot.D('.82'))
        self.assertLess(filled[0],bot.D('.90'))
        self.assertIsNone(bot.sell_fill(book,'yes',5,'.07'))
        self.assertIsNotNone(bot.sell_fill(book,'yes',2,'.07'))
    def test_live_ticker_is_the_price_and_a_quiet_coin_falls_back(self):
        now = bot.time.monotonic()
        with bot._SPOT_LOCK:
            bot._SPOTS['prices'] = {item['symbol']: bot.D('1') for item in bot.ASSETS}
            bot._SPOTS['seen'] = {item['symbol']: now for item in bot.ASSETS}
            bot._SPOTS['prices']['BTC'] = bot.D('61654.7')
            bot._SPOTS['seen']['DOGE'] = now - 30
        self.assertTrue(bot.apply_ticker({'type':'ticker','product_id':'ETH-USD','price':'1743.26'}))
        self.assertFalse(bot.apply_ticker({'type':'error'}))
        def fake_get(url, auth=False, ttl=0):
            self.assertIn('DOGE-USD', url)
            return {'data': {'amount': '0.15'}}
        with patch('bot.ensure_spots'), patch('bot.get', side_effect=fake_get):
            prices = bot.spots()
        self.assertEqual(prices['BTC'], bot.D('61654.7'))
        self.assertEqual(prices['ETH'], bot.D('1743.26'))
        self.assertEqual(prices['DOGE'], bot.D('0.15'))
        self.assertEqual(len(prices), len(bot.ASSETS))
    def test_a_fresh_book_beats_an_old_last_trade(self):
        with patch('bot.get', return_value={'bids':[['550.84','1']],'asks':[['550.95','1']]}):
            self.assertEqual(bot.book_mid('BNB', 0), bot.D('550.895'))
        old=(bot.utc()-bot.timedelta(seconds=20)).isoformat().replace('+00:00','Z')
        self.assertTrue(bot.apply_ticker({'type':'ticker','product_id':'BNB-USD','price':'550.70','time':old}))
        self.assertEqual(bot._SPOTS['prices']['BNB'], bot.D('550.895'))
    def test_expensive_tickets_get_a_smaller_stake_and_the_stop_waits_for_the_line(self):
        self.assertEqual(bot.edge_scale('0.80'), bot.D(1))
        self.assertEqual(bot.edge_scale('0.90'), bot.D('0.5'))
        self.assertEqual(bot.edge_scale('0.96'), bot.D('0.25'))
        self.assertFalse(bot.against_line('yes', '101', '100'))
        self.assertTrue(bot.against_line('yes', '99', '100'))
        self.assertTrue(bot.against_line('no', '101', '100'))
        self.assertFalse(bot.against_line('no', '99', '100'))
        self.assertEqual(bot.fair_stake('400', '0.40', 2), bot.D('40'))
        self.assertEqual(bot.fair_stake('1000', '0.40', 1, '250'), bot.D('250'))
        self.assertTrue(bot.confident_finish('0.85', 120))
        self.assertFalse(bot.confident_finish('0.84', 60))
        self.assertFalse(bot.confident_finish('0.90', 181))
        self.assertTrue(bot.ripping([1, 1.1, 1.2, 1.4, 1.8], 'yes'))
        self.assertFalse(bot.ripping([1, 1.1, 1.2, 1.4, 1.8], 'no'))
        self.assertFalse(bot.ripping([1, 1.4, 1.1, 1.5, 1.2], 'yes'))
        self.assertTrue(bot.momentum_band('0.55'))
        self.assertFalse(bot.momentum_band('0.85'))
        self.assertTrue(bot.confident_finish('0.96', 50, '0.95', 60))
        self.assertFalse(bot.confident_finish('0.90', 50, '0.95', 60))
        self.assertTrue(bot.double_down('0.95', 90))
        self.assertFalse(bot.double_down('0.94', 60))
        self.assertFalse(bot.double_down('0.99', 121))
        self.assertEqual(bot.skip_band('no', '0.82'), 'Under from 80¢ to 85¢ has been a losing band')
        self.assertEqual(bot.skip_band('no', '0.94'), 'Under from 90¢ to 99¢ does not pay enough when it misses')
        self.assertEqual(bot.skip_band('no', '0.87'), '85¢ to 90¢ lost money on both sides')
        self.assertEqual(bot.skip_band('yes', '0.87'), '85¢ to 90¢ lost money on both sides')
        self.assertIsNone(bot.skip_band('yes', '0.82'))
        self.assertIsNone(bot.skip_band('yes', '0.91'))
        quiet=[1]*33
        self.assertAlmostEqual(bot.volume_ratio(quiet), 1)
        self.assertFalse(bot.volume_surge(quiet))
        self.assertFalse(bot.volume_surge([1]*32+[3]))
        self.assertTrue(bot.volume_surge([1]*30+[1, 1, 9]))
        self.assertTrue(bot.volume_surge([1]*30+[3, 3, 3]))
        self.assertTrue(bot.volume_surge([1]*31+[3, 3]))
        self.assertIsNone(bot.volume_ratio([1]*10))
        db=bot.database(':memory:')
        self.assertTrue(bot.enter(db,'KXSOL15M-TEST','yes',4,bot.D('0.80'),self.cfg))
        self.assertTrue(bot.add_on(db,'KXSOL15M-TEST','yes',4,bot.D('0.95'),self.cfg))
        self.assertFalse(bot.add_on(db,'KXSOL15M-TEST','yes',4,bot.D('0.95'),self.cfg))
        contracts,cost,doubled=db.execute('SELECT contracts,cost,doubled FROM trades WHERE ticker=?',('KXSOL15M-TEST',)).fetchone()
        self.assertEqual(contracts, 8)
        self.assertEqual(doubled, 1)
        self.assertGreater(bot.D(cost), bot.D('6'))
        self.assertEqual(bot.fair_stake('25', '0.40', 8), bot.D('3.12'))
        self.assertTrue(bot.hold_for_print(30, '0.40'))
        self.assertTrue(bot.hold_for_print(300, '0.09'))
        self.assertFalse(bot.hold_for_print(300, '0.50'))
    def test_reset_paper_clears_tickets_and_restores_cash(self):
        db=bot.database(':memory:')
        bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg)
        self.assertEqual(bot.reset_paper(db), bot.D('25.00'))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM trades').fetchone()[0], 0)
    def test_duplicate_and_wallet(self):
        db=bot.database(':memory:')
        self.assertTrue(bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg))
        self.assertFalse(bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg))
        self.assertEqual(bot.cash(db),bot.D('20.13'))
    def test_settlement_idempotent(self):
        db=bot.database(':memory:')
        bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg)
        with patch('bot.get', return_value={'market':{'status':'finalized','result':'yes'}}):
            bot.settle(db); bot.settle(db)
        self.assertEqual(bot.cash(db),bot.D('26.13'))
    def test_cushion_scales_and_each_coin_is_independent(self):
        eth = dict(self.m, ticker='KXETH15M-TEST', floor_strike=1700)
        cfg = {'price_cushion': '100', 'entry_seconds': 300}
        anchor = bot.D(63000)
        self.assertEqual(bot.signal(eth, bot.D(1703), self.now, cfg, anchor=anchor), 'yes')
        self.assertIsNone(bot.signal(eth, bot.D(1702), self.now, cfg, anchor=anchor))
        self.assertIsNone(bot.signal(eth, bot.D(1700), self.now, cfg, anchor=anchor))
        self.assertIsNone(bot.signal(eth, bot.D(1699), self.now, cfg, anchor=anchor))
        self.assertEqual(bot.signal(eth, bot.D(1697), self.now, cfg, anchor=anchor), 'no')
        self.assertIsNone(bot.signal(dict(self.m, ticker='KXOTHER-TEST'), bot.D(80000), self.now))
        db = bot.database(':memory:')
        self.assertTrue(bot.enter(db, 'KXBTC15M-A', 'yes', 1, bot.D('.80'), self.cfg))
        self.assertTrue(bot.busy(db, 'KXBTC15M-B'))
        self.assertFalse(bot.busy(db, 'KXETH15M-A'))
    def test_loss_review_names_the_cause(self):
        early = bot.explain_loss('yes', 2, '0.34', '0.72', '0.66', {'status':'finalized','result':'yes','floor_strike':'60852.27','expiration_value':'60872.29'})
        self.assertIn('Sold too early', early)
        self.assertIn('Holding would have paid', early)
        wrong = bot.explain_loss('no', 12, '0.78', '9.51', '0', {'status':'finalized','result':'yes','floor_strike':'550.28','expiration_value':'550.60'})
        self.assertIn('Wrong side', wrong)
        self.assertIn('above the target', wrong)
        fee = bot.explain_loss('no', 4, '0.999', '4.006', '4', {'status':'finalized','result':'no','floor_strike':'61','expiration_value':'60'})
        self.assertIn('Right side, no profit', fee)
        self.assertEqual(bot.explain_loss('yes', 8, '0.58', '4.78', '8', None), '')
        won = bot.explain_win('yes', 8, '0.58', '4.78', '8', {'status':'finalized','result':'yes','floor_strike':'60497.18','expiration_value':'60577.25'})
        self.assertIn('Right side', won)
        self.assertIn('above the target', won)
        self.assertIn('$3.22', won)
    def test_ticker_and_missing_strike(self):
        from zoneinfo import ZoneInfo
        et = ZoneInfo('America/New_York')
        self.assertEqual(bot.ticker_for_close(datetime(2026,11,26,5,15,tzinfo=et)), 'KXBTC15M-26NOV260515-15')
        self.assertEqual(bot.ticker_for_close(datetime(2026,11,26,3,0,tzinfo=et)), 'KXBTC15M-26NOV260300-00')
        self.m['floor_strike'] = None
        self.assertIsNone(bot.signal(self.m, bot.D(70000), self.now))
    def test_unfinalized_no_credit(self):
        db=bot.database(':memory:')
        bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg)
        with patch('bot.get', return_value={'market':{'status':'closed','result':'yes'}}):
            bot.settle(db)
        self.assertEqual(bot.cash(db),bot.D('20.13'))
    def test_kalman_uses_one_return_per_second_and_quarter_kelly(self):
        import math
        burst=[{'time':10,'price':100},{'time':10.4,'price':50},{'time':11,'price':100}]
        self.assertAlmostEqual(bot.second_returns(burst)[0], math.log(100/50))
        self.assertEqual(bot.second_returns([{'time':0,'price':1},{'time':2,'price':1}]), [])
        mu=bot.kalman_mu([0.2], q=0.1, r=0.1, mu0=0, p0=0.1)
        self.assertAlmostEqual(mu, (2/3)*0.2)
        self.assertEqual(bot.fair_up_probability(100, 100, 0, 0.2, 25), 0.5)
        self.assertIsNone(bot.fair_up_probability(100, 100, 0, 0.2, 0))
        outlay=bot.kelly_outlay(1000, 0.70, '0.40', '0', '0.25', '0.02')
        self.assertEqual(outlay, bot.D('125.00'))
        self.assertIsNone(bot.kelly_outlay(1000, 0.41, '0.40', '0', '0.25', '0.02'))
        self.assertEqual(bot.usable_drift(1e-5, 9.5e-8), 0.0)
        found=bot.kalman_drift([0.05], q='1e-8', r='1e-6', mu0='0', p0='1e-8')
        self.assertGreater(abs(bot.usable_drift(*found)), 0)
        self.assertEqual(bot.fair_up_probability(100, 100, 0, 0.0001, 300), 0.5)
    def test_wanted_marks_a_small_ticket_that_pays(self):
        trades=[
            {'ticker':'KXBTC15M-TEST','closed':'x','cost':'10','payout':'45'},
            {'ticker':'KXETH15M-TEST','closed':'x','cost':'30','payout':'70'},
            {'ticker':'KXSOL15M-TEST','closed':'x','cost':'200','payout':'800'},
            {'ticker':'KXDOGE15M-TEST','closed':'x','cost':'15','payout':'18'},
        ]
        marks=bot.wanted_marks(trades)
        self.assertEqual(marks['BTC']['heist'], 2)
        self.assertEqual(marks['BTC']['paid'], 1)
        self.assertEqual(marks['ETH']['heist'], 1)
        self.assertEqual(marks['ETH']['paid'], 1)
        self.assertEqual(marks['SOL'], {'heist': 0, 'paid': 1})
        self.assertNotIn('DOGE', marks)
    def test_a_coin_within_a_fifth_of_a_percent_is_too_close(self):
        self.assertFalse(bot.far_enough(59632, 59631, '0.20'))
        self.assertTrue(bot.far_enough(59751, 59631, '0.20'))
        self.assertTrue(bot.far_enough(100, 100, '0'))
    def test_full_cushion_is_required_before_the_large_size(self):
        self.assertTrue(bot.past_full_cushion('yes', 59651, 59631, 20))
        self.assertFalse(bot.past_full_cushion('yes', 59640, 59631, 20))
        self.assertTrue(bot.past_full_cushion('no', 59610, 59631, 20))
        self.assertFalse(bot.past_full_cushion('no', 59625, 59631, 20))
    def test_a_manual_coin_can_be_bought_twice_in_one_round(self):
        db=bot.database(':memory:')
        ticker='KXSOL15M-26NOV300845-45'
        self.assertEqual(bot.trade_id(db, ticker), ticker)
        self.assertTrue(bot.enter(db, ticker, 'yes', 2, bot.D('.40'), self.cfg, market=ticker))
        second=bot.trade_id(db, ticker)
        self.assertTrue(second.startswith(ticker+'#'))
        self.assertTrue(bot.enter(db, second, 'no', 2, bot.D('.55'), self.cfg, market=ticker))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM trades WHERE closed IS NULL').fetchone()[0], 2)
        self.assertEqual({row[0] for row in db.execute('SELECT market FROM trades')}, {ticker})
        self.assertTrue(bot.traded_market(db, ticker))
        self.assertTrue(bot.busy(db, ticker))
    def test_a_swing_buy_is_marked_so_it_can_be_sold_early(self):
        db=bot.database(':memory:')
        self.assertTrue(bot.enter(db,'KXSOL15M-26NOV300830-30','yes',10,bot.D('0.33'),self.cfg,play='pop'))
        self.assertEqual(db.execute("SELECT play FROM trades").fetchone()[0], 'pop')
    def test_pop_exit_banks_the_rise_and_flattens_when_five_minutes_remain(self):
        self.assertEqual(bot.pop_exit('0.33', '0.42', 400, 10), 'gain')
        self.assertIsNone(bot.pop_exit('0.51', '0.60', 400, 80))
        self.assertIsNone(bot.pop_exit('0.33', '0.34', 280, 20, wrong_side=True))
        self.assertIsNone(bot.pop_exit('0.33', '0.34', 280, 50))
        self.assertEqual(bot.pop_exit('0.33', '0.34', 280, 50, wrong_side=True), 'flat')
        self.assertEqual(bot.pop_exit('0.64', '0.40', 400, 80, wrong_side=True, underwater=True), 'stop')
        self.assertEqual(bot.pop_exit('0.47', '0.70', 40, 60, late_entry=True), 'gain')
        self.assertEqual(bot.pop_exit('0.47', '0.48', 40, 60, late_entry=True), 'flat')
        self.assertEqual(bot.pop_exit('0.53', '0.70', 120, 40), 'gain')
        self.assertIsNone(bot.pop_exit('0.53', '0.70', 120, 40, halved=True))
        self.assertIsNone(bot.pop_exit('0.53', '0.55', 40, 60, late_entry=True, halved=True))
        self.assertEqual(bot.order_body('KXXRP15M-26NOV302230-30', 'yes', '0.47', 10, 'abc')['side'], 'bid')
        self.assertEqual(bot.order_body('KXXRP15M-26NOV302230-30', 'yes', '0.47', 10, 'abc')['price'], '0.4700')
        under=bot.order_body('KXXRP15M-26NOV302230-30', 'no', '0.47', 10, 'abc')
        self.assertEqual(under['side'], 'ask')
        self.assertEqual(under['price'], '0.5300')
        self.assertEqual(under['time_in_force'], 'immediate_or_cancel')
        with self.assertRaises(RuntimeError):
            bot.submit_live('KXXRP15M-26NOV302230-30', 'yes', '0.47', 1)
    def test_swing_follows_a_fast_move_that_is_already_through_the_line(self):
        now=1_000_000
        up=[{'time': now-30+i, 'price': 100+i*0.02} for i in range(31)]
        side, move=bot.swing_side(up, 100.6, 100)
        self.assertEqual(side, 'yes')
        self.assertGreater(move, 0.004)
        self.assertIsNone(bot.swing_side(up, 99, 100)[0])
        down=[{'time': now-30+i, 'price': 100-i*0.02} for i in range(31)]
        self.assertEqual(bot.swing_side(down, 99.4, 100)[0], 'no')
        flat=[{'time': now-30+i, 'price': 100} for i in range(31)]
        self.assertIsNone(bot.swing_side(flat, 101, 100)[0])
    def test_kalman_skips_an_under_priced_under_fifty_cents(self):
        points=[{'time': i, 'price': 100+(i%2)*0.01} for i in range(30)]
        book={'orderbook_fp': {'yes_dollars': [['0.70','100'],['0.69','100']], 'no_dollars': [['0.26','100'],['0.25','100']]}}
        offer, reason=bot.kalman_offer(points, 90, 100, 60, book, 1000, '0', {'warmup_returns': 5, 'vol_lookback': 20, 'minimum_edge': '0.02', 'under_min_price': '0.50', 'under_max_price': '0.80'})
        self.assertIsNone(offer)
        self.assertIn('50', reason)
    def test_side_depth_sums_each_book(self):
        book={'orderbook_fp':{'yes_dollars':[['0.40','10'],['0.30','2.5']],'no_dollars':[['0.20','4']]}}
        self.assertEqual(bot.side_depth(book), {'over':12.5,'under':4.0})
        self.assertIsNone(bot.side_depth({}))
    def test_account_pause_does_not_show_the_raw_error(self):
        prior = getattr(bot.account, 'last', None)
        try:
            bot.account.last = None
            with patch('bot.credentials', return_value=True), patch('bot.get', side_effect=RuntimeError('HTTP Error 429: Too Many Requests')):
                paused = bot.account()
            self.assertEqual(paused['error'], 'Kalshi is busy')
            bot.account.last = {'connected': True, 'balance': '12.00', 'portfolio': '0.00', 'error': None}
            with patch('bot.credentials', return_value=True), patch('bot.get', side_effect=RuntimeError('HTTP Error 429: Too Many Requests')):
                kept = bot.account()
            self.assertEqual(kept['balance'], '12.00')
            self.assertTrue(kept['connected'])
        finally:
            if prior is None:
                if hasattr(bot.account, 'last'):
                    del bot.account.last
            else:
                bot.account.last = prior
    def test_determined_result_credits_without_waiting_for_finalized(self):
        db=bot.database(':memory:')
        bot.enter(db,'test','yes',6,bot.D('.80'),self.cfg)
        with patch('bot.get', return_value={'market':{'status':'determined','result':'yes'}}):
            bot.settle(db)
        self.assertEqual(bot.cash(db),bot.D('26.13'))

if __name__ == '__main__': unittest.main()
