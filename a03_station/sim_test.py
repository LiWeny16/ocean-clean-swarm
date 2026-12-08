import json, time, urllib.request
B = 'http://127.0.0.1:8096'
def post(p, d={}):
    return json.loads(urllib.request.urlopen(urllib.request.Request(B + p, json.dumps(d).encode(), {'Content-Type': 'application/json'})).read())['msg']
def st(): return json.loads(urllib.request.urlopen(B + '/api/state').read())
def wait(sec):
    t0 = time.time()
    while time.time() - t0 < sec: s = st(); time.sleep(0.2)
    return s
print(post('/api/arm')); s = wait(1); print('start', s['p_cmd'], s['axis'])
for name, call, sec in [('x+10cm', ('/api/jog', {'dx': 0.10}), 6), ('z-25cm', ('/api/jog', {'dz': -0.25}), 10),
                        ('y-10cm', ('/api/jog', {'dy': -0.10}), 6), ('down', ('/api/down', {}), 12),
                        ('z-15cm', ('/api/jog', {'dz': -0.15}), 8)]:
    print(name, post(*call)); s = wait(sec)
    print('   cmd', s['p_cmd'], 'tgt', s['p_tgt'], 'axis', s['axis'], 'q', s['q_cmd'])
print(post('/api/rec_start', {'label': 'cap'})); wait(1); print(post('/api/grasp', {'on': True})); wait(1)
print(post('/api/jog', {'dz': 0.05})); wait(3); print(post('/api/rec_stop', {'result': 'success'}))
print('heartbeat test: silent 2 s after a 20 cm jog'); post('/api/jog', {'dx': -0.2}); time.sleep(2.0)
s = st(); print('   cmd', s['p_cmd'], 'tgt (should equal cmd, held)', s['p_tgt'])
print(post('/api/disarm'))
