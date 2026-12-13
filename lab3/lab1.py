import argparse
import csv
import heapq
import random
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

@dataclass(frozen=True)
class Packet:
    seq: int
    data: str

class Channel:
    def __init__(self, loss, seed, delay=1):
        self.loss, self.rng, self.delay = loss, random.Random(seed), delay
        self.events = []
        self.counter = 0
        self.sent = 0
    def schedule(self, time, kind, value):
        self.counter += 1
        heapq.heappush(self.events, (time, self.counter, kind, value))
    def send(self, time, packet):
        self.sent += 1
        if self.rng.random() >= self.loss:
            self.schedule(time + self.delay, 'data', packet)
    def ack(self, time, seq):
        self.schedule(time + self.delay, 'ack', seq)

class Receiver:
    def __init__(self, protocol, win, channel):
        self.protocol, self.win, self.channel = protocol, win, channel
        self.expected = 0
        self.buffer = {}
        self.delivered = []
    def receive(self, time, packet):
        seq = packet.seq
        if self.protocol == 'GBN':
            if seq == self.expected:
                self.delivered.append(packet.data)
                self.expected += 1
            self.channel.ack(time, self.expected - 1)
        else:
            if seq < self.expected:
                self.channel.ack(time, seq)
            elif seq < self.expected + self.win:
                self.buffer[seq] = packet.data
                self.channel.ack(time, seq)
                while self.expected in self.buffer:
                    self.delivered.append(self.buffer.pop(self.expected))
                    self.expected += 1

class Sender:
    def __init__(self, protocol, win, channel, messages, timeout):
        self.protocol, self.win, self.channel = protocol, win, channel
        self.messages, self.timeout = messages, timeout
        self.base = self.next = 0
        self.acked = set()
        self.timers = {}
        self.generation = 0
    def timer(self, time, seq):
        self.generation += 1
        self.timers[seq] = self.generation
        self.channel.schedule(time + self.timeout, 'timeout', (seq, self.generation))
    def transmit(self, time, seq):
        self.channel.send(time, Packet(seq, self.messages[seq]))
        if self.protocol == 'SR':
            self.timer(time, seq)
    def fill(self, time):
        while self.next < min(len(self.messages), self.base + self.win):
            if self.protocol == 'GBN' and self.next == self.base:
                self.timer(time, -1)
            self.transmit(time, self.next)
            self.next += 1
    def acknowledge(self, time, seq):
        if self.protocol == 'GBN':
            if self.base <= seq < self.next:
                self.base = seq + 1
                self.timers.pop(-1, None)
                if self.base < self.next:
                    self.timer(time, -1)
        elif self.base <= seq < self.next:
            self.acked.add(seq)
            self.timers.pop(seq, None)
            while self.base in self.acked:
                self.acked.remove(self.base)
                self.base += 1
        self.fill(time)
    def expire(self, time, token):
        seq, generation = token
        if self.timers.get(seq) != generation:
            return
        if self.protocol == 'GBN':
            for i in range(self.base, self.next):
                self.transmit(time, i)
            self.timer(time, -1)
        else:
            self.transmit(time, seq)

def simulate(protocol, win, loss, count=100, seed=42, timeout=4):
    if protocol not in ('GBN', 'SR') or win < 1 or count < 1 or not 0 <= loss < 1 or timeout <= 2:
        raise ValueError('Invalid parameters: WIN >= 1, count >= 1, 0 <= loss < 1, timeout > 2')
    messages = [f'Message {i}' for i in range(count)]
    channel = Channel(loss, seed)
    receiver = Receiver(protocol, win, channel)
    sender = Sender(protocol, win, channel, messages, timeout)
    sender.fill(0)
    while sender.base < count:
        time, _, kind, value = heapq.heappop(channel.events)
        if kind == 'data': receiver.receive(time, value)
        elif kind == 'ack': sender.acknowledge(time, value)
        else: sender.expire(time, value)
    assert receiver.delivered == messages
    return {'sent': channel.sent, 'overhead': 100 * (channel.sent-count)/count,
            'efficiency': count/channel.sent, 'time': time}

def experiment(output, count=100, repeats=100):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for protocol in ('GBN', 'SR'):
        for win in (1, 3, 5, 10):
            for percent in range(0, 51, 5):
                results = [simulate(protocol, win, percent/100, count, seed) for seed in range(repeats)]
                rows.append(dict(protocol=protocol, win=win, loss_percent=percent,
                                 **{k: mean(r[k] for r in results) for k in results[0]}))
    with (output/'results.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    for protocol in ('GBN', 'SR'):
        fig, ax = plt.subplots(figsize=(8, 4.7))
        for win in (1, 3, 5, 10):
            r = [x for x in rows if x['protocol']==protocol and x['win']==win]
            ax.plot([x['loss_percent'] for x in r], [x['overhead'] for x in r], marker='o', label=f'WIN = {win}')
        ax.set(title=protocol, xlabel='Вероятность потери пакета, %', ylabel='Накладные расходы, %')
        ax.grid(alpha=.3); ax.legend(); fig.tight_layout(); fig.savefig(output/f'{protocol}.png', dpi=180); plt.close(fig)
    return rows

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--protocol', choices=['GBN','SR'], default='GBN')
    parser.add_argument('--win', type=int, default=3)
    parser.add_argument('--errors', type=float, default=20, help='Loss percentage')
    parser.add_argument('--count', type=int, default=100)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--experiment', action='store_true')
    parser.add_argument('--output', type=Path, default=Path(__file__).parent)
    args = parser.parse_args()
    if args.experiment: experiment(args.output, args.count)
    else: print(simulate(args.protocol, args.win, args.errors/100, args.count, args.seed))