# -*- coding: utf-8 -*-
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
import delivery
tmp = tempfile.mkdtemp(prefix='demo_')
q = delivery.DeliveryQueue(os.path.join(tmp, 'q.db'))
ev = q.enqueue('push', '奶奶，有一阵子没看到您了，您还好吗？')
print('[待发送状态]', q.dual_state()['text'])
now = int(time.time())
q.mark_sent(ev, sent_ts=now + 45)   # 模拟断网 45s 后恢复补发
print('[补发后状态]', q.dual_state()['text'])
d = q.dual_state()
print('[统计] delivered=%d recovered=%d' % (d['delivered'], d['recovered']))
