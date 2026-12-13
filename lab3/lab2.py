"""Учебная модель OSPF: HELLO, LSA flooding, SPF и пересылка данных."""
import argparse
import csv
import heapq
import random
from pathlib import Path
from dataclasses import dataclass, field

@dataclass
class Router:
    id: int
    seq: int = 0
    lsdb: dict = field(default_factory=dict)
    neighbors: tuple = ()
    routes: dict = field(default_factory=dict)

    def hello(self, neighbors):
        neighbors = tuple(sorted(neighbors))
        if self.seq == 0 or neighbors != self.neighbors:
            self.neighbors = neighbors
            self.seq += 1
            self.lsdb[self.id] = (self.seq, neighbors)

    def receive(self, origin, lsa):
        if origin not in self.lsdb or lsa[0] > self.lsdb[origin][0]:
            self.lsdb[origin] = lsa
            return True
        return False

    def spf(self):
        # Используются только двусторонние связи из локальной LSDB.
        graph = {u: ns for u, (_, ns) in self.lsdb.items()}
        best = {self.id: (0, (self.id,))}
        queue = [(0, (self.id,))]
        while queue:
            d, path = heapq.heappop(queue)
            u = path[-1]
            if best[u] != (d, path):
                continue
            for v in graph.get(u, ()):
                if u not in graph.get(v, ()):
                    continue
                candidate = (d + 1, path + (v,))
                if v not in best or candidate < best[v]:
                    best[v] = candidate
                    heapq.heappush(queue, candidate)
        self.routes = {v: (d, path[1] if d else self.id) for v, (d, path) in best.items()}

class Network:
    def __init__(self, topology, n=8):
        if n < 3:
            raise ValueError('Требуется не менее 3 маршрутизаторов')
        self.routers = [Router(i) for i in range(n)]
        if topology == 'star':
            self.original = {(0, i) for i in range(1, n)}
        else:
            self.original = {(i, i+1) for i in range(n-1)}
            if topology == 'ring':
                self.original.add((0, n-1))
        self.links = self.original.copy()
        self.converge()

    def converge(self):
        # Один раунд HELLO: обнаружение текущих соседей.
        adj = {r.id: [] for r in self.routers}
        for u, v in self.links:
            adj[u].append(v); adj[v].append(u)
        for r in self.routers:
            r.hello(adj[r.id])
        # Синхронный обмен LSDB между соседями, включая восстановленные связи.
        rounds = messages = 0
        while True:
            snapshots = [r.lsdb.copy() for r in self.routers]
            changed = False
            rounds += 1
            for u, v in sorted(self.links):
                for src, dst in ((u,v),(v,u)):
                    for origin, lsa in snapshots[src].items():
                        messages += 1
                        changed |= self.routers[dst].receive(origin, lsa)
            if not changed:
                break
        for r in self.routers:
            r.spf()
        self.validate()
        return rounds, messages

    def send(self, src, dst, payload):
        path = [src]
        while src != dst:
            route = self.routers[src].routes.get(dst)
            if route is None:
                return None, path
            nxt = route[1]
            if tuple(sorted((src,nxt))) not in self.links or nxt in path:
                return None, path
            path.append(nxt); src = nxt
        return payload, path

    def validate(self):
        # Независимый эталон: алгоритм Флойда–Уоршелла по физической сети.
        n = len(self.routers); inf = float('inf')
        d = [[0 if i == j else inf for j in range(n)] for i in range(n)]
        for u,v in self.links:
            d[u][v] = d[v][u] = 1
        for k in range(n):
            for i in range(n):
                for j in range(n):
                    d[i][j] = min(d[i][j], d[i][k]+d[k][j])
        for i,r in enumerate(self.routers):
            for j in range(n):
                result,path = self.send(i,j,'test')
                if d[i][j] == inf:
                    assert j not in r.routes and result is None
                else:
                    assert r.routes[j][0] == d[i][j] and result == 'test' and len(path)-1 == d[i][j]
        return d

def experiment(out):
    import matplotlib.pyplot as plt
    rows = []
    for topology in ('line','ring','star'):
        for percent in range(0,51,5):
            reach = []; distance = []; rounds = []
            for seed in range(100):
                net = Network(topology); rng = random.Random(seed)
                net.links = {e for e in sorted(net.original) if rng.random() >= percent/100}
                r,_ = net.converge(); rounds.append(r)
                d = net.validate(); n = len(d)
                finite = [d[i][j] for i in range(n) for j in range(n) if i != j and d[i][j] != float('inf')]
                reach.append(len(finite)/(n*(n-1))*100); distance.extend(finite)
                net.links = net.original.copy(); net.converge()
            rows.append(dict(topology=topology, errors=percent, reachable_pct=sum(reach)/100, mean_hops=sum(distance)/len(distance) if distance else 0, mean_rounds=sum(rounds)/100))
    with (out/'results.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
    names={'line':'Линейная','ring':'Кольцо','star':'Звезда'}
    for key,label,file in [('reachable_pct','Достижимые пары, %','reachability.png'),('mean_rounds','Раунды обмена LSA','convergence.png'),('mean_hops','Средняя длина пути, переходов','hops.png')]:
        fig,ax=plt.subplots(figsize=(8,4.2))
        for t in names:
            data=[r for r in rows if r['topology']==t]
            ax.plot([r['errors'] for r in data],[r[key] for r in data],marker='o',label=names[t])
        ax.set(xlabel='Вероятность разрыва связи, %',ylabel=label); ax.grid(alpha=.3); ax.legend(); fig.tight_layout(); fig.savefig(out/file,dpi=160); plt.close(fig)
    fig,axes=plt.subplots(1,3,figsize=(10,3.2))
    import math
    for ax,t in zip(axes,names):
        net=Network(t); n=8
        pos={i:(i,0) for i in range(n)} if t=='line' else {i:(math.cos(2*math.pi*i/(n if t=='ring' else n-1)),math.sin(2*math.pi*i/(n if t=='ring' else n-1))) for i in range(n)}
        if t=='star': pos={0:(0,0),**{i:(math.cos(2*math.pi*(i-1)/7),math.sin(2*math.pi*(i-1)/7)) for i in range(1,8)}}
        for u,v in net.links: ax.plot([pos[u][0],pos[v][0]],[pos[u][1],pos[v][1]],color='gray')
        for i,(x,y) in pos.items(): ax.scatter(x,y,s=220,color='steelblue',zorder=3); ax.text(x,y,str(i),ha='center',va='center',color='white',fontsize=8,zorder=4)
        ax.set_title(names[t]); ax.set_aspect('equal'); ax.axis('off'); ax.margins(.18)
    fig.tight_layout(); fig.savefig(out/'topologies.png',dpi=180); plt.close(fig)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--topology',choices=['line','ring','star'],default='ring'); p.add_argument('--routers',type=int,default=8); p.add_argument('--errors',type=float,default=20); p.add_argument('--seed',type=int,default=42); p.add_argument('--experiment',action='store_true'); a=p.parse_args()
    if not 0<=a.errors<=100: p.error('errors: 0..100')
    if a.experiment: experiment(Path(__file__).resolve().parent); return
    net=Network(a.topology,a.routers)
    def show(label):
        print(label)
        for r in net.routers: print('R',r.id,sorted(r.routes.items()))
        print('Сообщение:',net.send(0,a.routers-1,'Hello'))
    show('До разрывов (назначение: (стоимость, следующий узел))')
    rng=random.Random(a.seed); net.links={e for e in sorted(net.original) if rng.random()>=a.errors/100}; print('Разрывы:',sorted(net.original-net.links)); print('Сходимость:',net.converge()); show('После разрывов')
    net.links=net.original.copy(); net.converge(); show('После восстановления')
if __name__=='__main__': main()