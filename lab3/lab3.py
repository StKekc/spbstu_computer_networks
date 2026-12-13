"""ARQ over a dynamic routed network; discrete-event teaching model."""
import argparse, csv, random, json, hashlib
from pathlib import Path
from statistics import mean
from lab1 import Channel, Sender, Receiver
from lab2 import Network

class RoutedChannel(Channel):
    def __init__(self, net, src, dst, loss, seed):
        super().__init__(loss, seed)
        self.net, self.src, self.dst = net, src, dst
        self.hops = self.acks = self.drops = self.changes = self.lsa = 0
        self.history = []
        self.versions = {e: 0 for e in net.original}
    def send(self, time, packet):
        self.sent += 1
        self.forward(time, 'data', packet, self.src, self.dst, 2*len(self.net.routers))
    def ack(self, time, seq):
        self.acks += 1
        self.forward(time, 'ack', seq, self.dst, self.src, 2*len(self.net.routers))
    def forward(self, time, kind, value, u, dst, ttl):
        if u == dst:
            self.schedule(time, kind, value); return
        route = self.net.routers[u].routes.get(dst)
        if not route or not ttl:
            self.drops += 1; return
        v = route[1]; edge = tuple(sorted((u,v)))
        if edge not in self.net.links:
            self.drops += 1; return
        self.hops += 1
        if self.rng.random() < self.loss:
            self.drops += 1; return
        self.schedule(time+1, 'hop', (kind,value,v,dst,ttl-1,edge,self.versions[edge]))
    def arrive(self,time,event):
        kind,value,v,dst,ttl,edge,version = event
        if edge not in self.net.links or self.versions[edge] != version:
            self.drops += 1; return
        self.forward(time,kind,value,v,dst,ttl)
    def change(self,time,edge,up):
        if (edge in self.net.links) == up: return
        self.versions[edge] += 1
        if up: self.net.links.add(edge)
        else: self.net.links.discard(edge)
        rounds, lsa = self.net.converge(); self.lsa += lsa; self.changes += 1
        _,path = self.net.send(self.src,self.dst,'probe')
        self.history.append(dict(time=time,edge=edge,up=up,path=path,reachable=self.dst in self.net.routers[self.src].routes,rounds=rounds))

def endpoints(topology,n): return (1,n-1) if topology=='star' else (0,n//2 if topology=='ring' else n-1)

def transfer(net,src,dst,messages,protocol,win,loss,seed,timeout,events=(),limit=5000):
    c=RoutedChannel(net,src,dst,loss,seed)
    s=Sender(protocol,win,c,messages,timeout); r=Receiver(protocol,win,c)
    for t,e,up in events: c.schedule(t,'change',(e,up))
    s.fill(0); time=0
    while s.base<len(messages) and c.events:
        time,_,kind,value = __import__('heapq').heappop(c.events)
        if time>limit: time=limit; break
        if kind=='data': r.receive(time,value)
        elif kind=='ack': s.acknowledge(time,value)
        elif kind=='timeout': s.expire(time,value)
        elif kind=='hop': c.arrive(time,value)
        else: c.change(time,*value)
    assert r.delivered == messages[:len(r.delivered)]
    success=s.base==len(messages)
    if success: assert r.delivered==messages
    return dict(success=success,delivered=len(r.delivered),sent=c.sent,retries=c.sent-s.next,acks=c.acks,hops=c.hops,drops=c.drops,time=time,goodput=len(r.delivered)/max(time,1),changes=c.changes,lsa=c.lsa,history=c.history),r.delivered

def schedule(net,seed,rate,repair=10,horizon=100):
    rng=random.Random(seed); out=[]
    if rate==0:return out
    for e in sorted(net.original):
        t=rng.expovariate(rate)
        while t<horizon:
            out.append((t,e,False)); t+=rng.expovariate(1/repair); out.append((t,e,True)); t+=rng.expovariate(rate)
    return sorted(out)

def simulate(protocol='SR',topology='ring',n=6,win=5,loss=.1,seed=42,rate=0,timeout=None,count=48,forced=False):
    net=Network(topology,n); src,dst=endpoints(topology,n)
    events=schedule(net,seed+10000,rate)
    if forced:
        _,path=net.send(src,dst,'probe'); edge=tuple(sorted(path[:2])); events=[(3,edge,False),(35,edge,True)]
    # Conservative timeout based on maximum simple path, not only initial RTT.
    return transfer(net,src,dst,[f'block-{i}' for i in range(count)],protocol,win,loss,seed,timeout or 2*n+2,events)[0]

def backup(topology,protocol,seed=42,loss=.1):
    net=Network(topology,6); src,dst=endpoints(topology,6)
    data=[bytes((i+j)%256 for j in range(64)) for i in range(48)]
    digest=lambda blocks:hashlib.sha256(b''.join(blocks)).hexdigest()
    replicas=sorted((v for v in net.routers[src].routes if v!=src),key=lambda v:(net.routers[src].routes[v][0],v))[:2]
    saved={}; retries=0
    for v in replicas:
        s,blocks=transfer(net,src,v,data,protocol,5,loss,seed+v,14); retries+=s['retries']
        if s['success'] and digest(blocks)==digest(data): saved[v]=blocks
    # Failure scenarios leave at least one replica reachable.
    edge={'line':(1,2),'ring':(2,3),'star':(0,2)}[topology]
    net.links.discard(edge); net.converge()
    reachable=[v for v in saved if dst in net.routers[v].routes]
    if not reachable:return dict(topology=topology,protocol=protocol,replicas=replicas,edge=edge,success=False,retries=retries)
    v=min(reachable,key=lambda v:(net.routers[v].routes[dst][0],v)); _,path=net.send(v,dst,'probe')
    s,blocks=transfer(net,v,dst,saved[v],protocol,5,loss,seed+99,14); retries+=s['retries']
    return dict(topology=topology,protocol=protocol,replicas=replicas,edge=edge,selected=v,path=path,success=s['success'] and digest(blocks)==digest(data),retries=retries)

def experiment(out):
    import matplotlib; matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    rows=[]
    def sweep(series,values,**fixed):
        for x in values:
            for protocol in ('GBN','SR'):
                params=dict(fixed); params[series]=x
                runs=[simulate(protocol=protocol,seed=i,**params) for i in range(30)]
                rows.append(dict(series=series,x=x,protocol=protocol,**{k:mean(r[k] for r in runs) for k in ('success','delivered','sent','retries','hops','time','goodput','changes','lsa')}))
    sweep('loss',[0,.05,.1,.15,.2,.3]); sweep('topology',['line','ring','star']); sweep('n',[4,6,8,10],topology='line'); sweep('rate',[0,.005,.02,.05],loss=.05); sweep('timeout',[4,8,14,24,40],rate=.02,loss=.05)
    with (out/'results.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    for series,xlabel in [('loss','Вероятность потери на переходе'),('topology','Топология'),('n','Количество маршрутизаторов в линии'),('rate','Интенсивность отказов на канал, 1/такт'),('timeout','Тайм-аут, такты')]:
        fig,axes=plt.subplots(1,2,figsize=(10,4))
        for protocol in ('GBN','SR'):
            rr=[r for r in rows if r['series']==series and r['protocol']==protocol]; xx=[r['x'] for r in rr]
            for ax,k,label in zip(axes,['retries','goodput'],['Повторные отправки DATA','Полезная скорость, блок/такт']):
                ax.plot(xx,[r[k] for r in rr],marker='o',label=protocol);ax.set(xlabel=xlabel,ylabel=label);ax.grid(alpha=.3);ax.legend()
        fig.tight_layout();fig.savefig(out/f'{series}.png',dpi=150);plt.close(fig)
    demos=[dict(topology=t,protocol=p,**simulate(p,t,forced=True)) for t in ('line','ring','star') for p in ('GBN','SR')]
    copies=[backup(t,p) for t in ('line','ring','star') for p in ('GBN','SR')]
    assert all(r['success'] for r in demos+copies)
    assert all(r['success']==1 for r in rows)
    (out/'demo.json').write_text(json.dumps(dict(reroute=demos,backup=copies),indent=2,ensure_ascii=False),encoding='utf-8')
    return rows

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--protocol',choices=['GBN','SR'],default='SR');p.add_argument('--topology',choices=['line','ring','star'],default='ring');p.add_argument('--win',type=int,default=5);p.add_argument('--errors',type=float,default=10);p.add_argument('--rate',type=float,default=0);p.add_argument('--timeout',type=float);p.add_argument('--seed',type=int,default=42);p.add_argument('--forced',action='store_true');p.add_argument('--backup',action='store_true');p.add_argument('--experiment',action='store_true');a=p.parse_args()
    if a.win<1 or not 0<=a.errors<100 or a.rate<0 or (a.timeout is not None and a.timeout<=0):p.error('Invalid parameters')
    if a.experiment:experiment(Path(__file__).parent)
    elif a.backup: print(backup(a.topology,a.protocol,a.seed,a.errors/100))
    else: print(simulate(a.protocol,a.topology,win=a.win,loss=a.errors/100,seed=a.seed,rate=a.rate,timeout=a.timeout,forced=a.forced))