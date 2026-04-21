#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
โคยลาว (Koi Lao) - เกมไพ่
กฎกติกาตามที่กำหนด: แต้ม 2>A>K>Q>J>10>9>8>7>6>5>4>3
"""

import random
import os
import sys
from typing import List, Optional, Tuple

# Force UTF-8 output on Windows
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stdin.reconfigure(encoding='utf-8', errors='replace')

# ─────────────────────────────────────────
#  ค่าคงที่
# ─────────────────────────────────────────
RANKS      = ['3','4','5','6','7','8','9','10','J','Q','K','A','2']
RANK_VAL   = {r: i for i, r in enumerate(RANKS)}          # 3=0 … 2=12
SUITS      = ['♣','♦','♥','♠']                            # ดำ แดง แดง ดำ
SUIT_VAL   = {s: i for i, s in enumerate(SUITS)}
SUIT_COLOR = {'♣':'ดำ','♦':'แดง','♥':'แดง','♠':'ดำ'}
HIGH_RANKS = {'J','Q','K','A'}                             # ตองชนะใบเดียวได้
FACE_RANKS = {'J','Q','K'}                                 # ฝรั่ง


# ─────────────────────────────────────────
#  ไพ่
# ─────────────────────────────────────────
class Card:
    __slots__ = ('rank','suit')

    def __init__(self, rank: str, suit: str):
        self.rank = rank
        self.suit = suit

    @property
    def color(self) -> str:
        return SUIT_COLOR[self.suit]

    @property
    def rv(self) -> int:
        return RANK_VAL[self.rank]

    @property
    def sv(self) -> int:
        return SUIT_VAL[self.suit]

    def __str__(self):
        return f"{self.rank}{self.suit}"

    def __repr__(self):
        return str(self)

    def __lt__(self, other: 'Card'):
        return (self.rv, self.sv) < (other.rv, other.sv)

    def __eq__(self, other):
        return self.rank == other.rank and self.suit == other.suit

    def __hash__(self):
        return hash((self.rank, self.suit))


class Deck:
    def __init__(self):
        self.cards: List[Card] = [Card(r, s) for s in SUITS for r in RANKS]
        random.shuffle(self.cards)

    def deal(self, n: int) -> List[Card]:
        hand, self.cards = self.cards[:n], self.cards[n:]
        return hand


# ─────────────────────────────────────────
#  จำแนกมือไพ่
# ─────────────────────────────────────────
def classify(cards: List[Card]) -> Optional[str]:
    """คืน 'SINGLE'|'PAIR'|'TRIPLE'|'QUAD'|'STR3'|'STR4' หรือ None"""
    n = len(cards)
    if n == 0:
        return None
    if n == 1:
        return 'SINGLE'

    ranks = [c.rank for c in cards]

    if n == 2:
        if ranks[0] != ranks[1]:
            return None
        if len({SUIT_COLOR[c.suit] for c in cards}) != 1:
            return None
        return 'PAIR'

    if n == 3:
        if len(set(ranks)) == 1:
            return 'TRIPLE'
        sc = sorted(cards)
        v = [c.rv for c in sc]
        if v[1]-v[0] == 1 and v[2]-v[1] == 1 and len({c.suit for c in sc}) == 1:
            return 'STR3'
        return None

    if n == 4:
        if len(set(ranks)) == 1:
            return 'QUAD'
        sc = sorted(cards)
        v = [c.rv for c in sc]
        if (v[1]-v[0]==1 and v[2]-v[1]==1 and v[3]-v[2]==1
                and len({c.suit for c in sc}) == 1):
            return 'STR4'
        return None

    return None


def _top(cards: List[Card]) -> Card:
    return max(cards)


def beats(table: List[Card], play: List[Card]) -> bool:
    """True ถ้า play ชนะ table ได้ตามกฎโคยลาว"""
    if not table:
        return True

    tt = classify(table)
    pt = classify(play)
    if pt is None:
        return False

    # QUAD ชนะทุก type ยกเว้น QUAD ที่สูงกว่า
    if pt == 'QUAD':
        if tt == 'QUAD':
            return _top(play) > _top(table)
        return True

    # STR4 ชนะทุก type รวม 2 ยกเว้น QUAD
    if pt == 'STR4':
        if tt == 'QUAD':
            return False
        if tt == 'STR4':
            return _top(play) > _top(table)
        return True

    if pt == 'STR3':
        if tt != 'STR3':
            return False
        if _top(play).suit != _top(table).suit:
            return False
        return _top(play) > _top(table)

    if pt == 'TRIPLE':
        if tt == 'SINGLE':
            return table[0].rank in {'10','J','Q','K','A'}
        if tt == 'TRIPLE':
            return _top(play) > _top(table)
        return False

    # PAIR ต้องสีเดียวกันจึงจะชนะ PAIR
    if pt == 'PAIR':
        if tt != 'PAIR':
            return False
        if len({c.color for c in play}) != 1:
            return False
        return _top(play) > _top(table)

    # SINGLE: ต้องดอกเดียวกัน (ตามดอกและสีนั้นๆ) และแต้มสูงกว่า
    if pt == 'SINGLE' and tt == 'SINGLE':
        if play[0].suit != table[0].suit:
            return False
        return play[0].rv > table[0].rv

    return False


# ─────────────────────────────────────────
#  ไพ่พิเศษ (สำหรับน็อก)
# ─────────────────────────────────────────
SpecialHand = Tuple[str, int, List[Card]]

def find_specials(hand: List[Card]) -> List[SpecialHand]:
    """คืน list ของ (ชื่อ, ตัวคูณ, ไพ่ที่ใช้)"""
    found: List[SpecialHand] = []
    by_rank: dict = {}
    for c in hand:
        by_rank.setdefault(c.rank, []).append(c)

    # ตอง 2222 → x10
    twos = by_rank.get('2', [])
    if len(twos) == 4:
        found.append(('ตอง 2222', 10, twos[:]))

    # ตอง 3 ใบ 10/J/Q/K/A → x5
    high = {'10', 'J', 'Q', 'K', 'A'}
    for rank in high:
        cards = by_rank.get(rank, [])
        if len(cards) >= 3:
            found.append((f'ตอง {rank}', 5, cards[:3]))

    # ตอง 4 ตัวอื่นๆ → x5
    # for rank, cards in by_rank.items():
    #     if rank != '2' and len(cards) == 4:
    #         found.append((f'ตอง {rank}x4', 5, cards[:]))

    # ไพ่สีเดียวทั้งมือ (≥9 ใบ) → x5
    if len(hand) >= 9 and len({c.color for c in hand}) == 1:
        found.append((f'ไพ่สี {len(hand)} ใบ', 5, hand[:]))

    # ไพ่เรียง ≥5 ดอกเดียวกัน → x5
    # by_suit: dict = {}
    # for c in hand:
    #     by_suit.setdefault(c.suit, []).append(c)

    # best_run: Optional[List[Card]] = None
    # for cards in by_suit.values():
    #     sc = sorted(cards)
    #     cur: List[Card] = [sc[0]]
    #     for i in range(1, len(sc)):
    #         if sc[i].rv - sc[i-1].rv == 1:
    #             cur.append(sc[i])
    #         else:
    #             if len(cur) >= 5 and (best_run is None or len(cur) > len(best_run)):
    #                 best_run = cur[:]
    #             cur = [sc[i]]
    #     if len(cur) >= 5 and (best_run is None or len(cur) > len(best_run)):
    #         best_run = cur[:]
    # if best_run:
    #     found.append((f'ไพ่เรียง {len(best_run)} ดอกเดียวกัน', 5, best_run))

    # ไพ่ต่ำสิบ (ทุกใบเป็น 3-9) → x5
    low = {'3','4','5','6','7','8','9'}
    if all(c.rank in low for c in hand):
        found.append(('ไพ่ต่ำสิบ', 5, hand[:]))

    # # ไพ่ 5 ขอบ / ฝรั่ง (J-Q-K ≥5 ใบ) → x5
    # faces = [c for c in hand if c.rank in FACE_RANKS]
    # if len(faces) >= 5:
    #     found.append(('ไพ่ 5 ขอบ (J-Q-K)', 5, faces[:]))

    return found


# ─────────────────────────────────────────
#  ผู้เล่น
# ─────────────────────────────────────────
class Player:
    def __init__(self, name: str, chips: int = 10000):
        self.name    = name
        self.hand:   List[Card] = []
        self.chips   = chips
        self.played  = 0       # จำนวนใบที่ลงในรอบนี้

    def show_hand(self) -> str:
        return '  '.join(f"[{i+1}]{c}" for i, c in enumerate(self.hand))

    def remove(self, cards: List[Card]):
        for c in cards:
            self.hand.remove(c)
        self.played += len(cards)


# ─────────────────────────────────────────
#  เกม
# ─────────────────────────────────────────
SEP  = '─' * 56
SEP2 = '═' * 56

def clear():
    os.system('cls' if os.name == 'nt' else 'clear')

def header(text: str):
    print(f"\n{SEP2}")
    print(f"  {text}")
    print(SEP2)

def divider():
    print(SEP)


class KoiLaoGame:
    def __init__(self, players: List[Player], bet: int = 250):
        self.players  = players
        self.bet      = bet
        self.n        = len(players)
        self.table:   List[Card] = []
        self.passes   = 0
        self.current  = 0

    # ── ตั้งค่ารอบ ─────────────────────────
    def _setup(self):
        deck = Deck()
        cards_each = min(9, 52 // self.n)
        self.table  = []
        self.passes = 0
        for p in self.players:
            p.hand   = sorted(deck.deal(cards_each))
            p.played = 0
        # ผู้เล่นที่มี 3♣ เริ่มก่อน
        self.current = 0
        for i, p in enumerate(self.players):
            if any(c.rank == '3' and c.suit == '♣' for c in p.hand):
                self.current = i
                break

    # ── แสดงโต๊ะ ───────────────────────────
    def _show_table(self):
        table_str = ' '.join(str(c) for c in self.table) if self.table else '(ว่าง)'
        print(f"\n  ไพ่บนโต๊ะ : {table_str}")
        divider()

    # ── รับคำสั่งผู้เล่น ────────────────────
    def _prompt(self, p: Player):
        """
        คืน:  List[Card]  – ไพ่ที่เลือกลง
              'PASS'      – ผ่าน
              'KNOCK'     – น็อก
        """
        while True:
            self._show_table()
            specials = find_specials(p.hand)
            sp_hint  = f"  ★ มีไพ่พิเศษ {len(specials)} ชั้น!" if specials else ""
            print(f"  {p.name}  |  ไพ่ {len(p.hand)} ใบ  |  ชิป {p.chips:,}{sp_hint}")
            print(f"  {p.show_hand()}")
            print()
            print("  คำสั่ง : ตัวเลขไพ่ (เช่น 1  หรือ 1 2 3)  |  [p] ผ่าน  |  [n] น็อก")

            cmd = input("  ▶ ").strip().lower()

            if cmd == 'p':
                return 'PASS'

            if cmd == 'n':
                if not find_specials(p.hand):
                    print("  ✗ ไม่มีไพ่พิเศษในมือ ไม่สามารถน็อกได้")
                    continue
                return 'KNOCK'

            try:
                idxs = [int(x) - 1 for x in cmd.split()]
                if not idxs or not all(0 <= i < len(p.hand) for i in idxs):
                    print("  ✗ หมายเลขนอกช่วง")
                    continue
                sel = [p.hand[i] for i in idxs]
                ht  = classify(sel)
                if ht is None:
                    print("  ✗ ไพ่ที่เลือกไม่ถูกกฎ (ใบเดียว/คู่/ตอง/เรียง)")
                    continue
                if not beats(self.table, sel):
                    print("  ✗ ไม่สามารถชนะไพ่บนโต๊ะได้")
                    continue
                return sel
            except ValueError:
                print("  ✗ กรุณาใส่ตัวเลข")

    # ── คิดเงิน ─────────────────────────────
    def _pay(self, winner: Player, specials: Optional[List[SpecialHand]] = None):
        header(f"การคิดเงิน  —  ผู้ชนะ : {winner.name}")
        tiers = len(specials) if specials else 0
        total = 0

        for p in self.players:
            if p is winner:
                continue

            left       = len(p.hand)
            short_play = p.played < 2

            if specials:
                if tiers == 1:
                    mult = specials[0][1]
                    amt  = self.bet * mult * left
                    note = f"เดิมพัน {self.bet} × ไพ่ {left} ใบ × x{mult}"
                    if short_play:
                        amt  = int(amt * 2 * 1.05)
                        note += " × เบิ้ล × +5%"
                else:
                    # หลายชั้น: เดิมพัน × จำนวนชั้น × ไพ่ในมือ
                    amt  = self.bet * tiers * left
                    note = f"เดิมพัน {self.bet} × {tiers} ชั้น × ไพ่ {left} ใบ"
                    if short_play:
                        amt  = int(amt * 1.05)
                        note += " +5%"
            else:
                amt  = self.bet * left
                note = f"เดิมพัน {self.bet} × ไพ่ {left} ใบ"
                if short_play:
                    amt  = int(amt * 2 * 1.05)
                    note += " × เบิ้ล × +5%"

            print(f"  {p.name:12s}  {note}  =  {amt:,}")
            p.chips -= amt
            total   += amt

        winner.chips += total
        print(f"\n  {winner.name} ได้รับ +{total:,}  →  รวม {winner.chips:,} ชิป")

    # ── เล่นหนึ่งรอบ ─────────────────────────
    def play_round(self) -> Player:
        self._setup()

        header(f"รอบใหม่  |  เดิมพัน {self.bet:,} ต่อใบ")
        for p in self.players:
            print(f"  {p.name:12s} : {p.chips:>8,} ชิป  |  ไพ่ {len(p.hand)} ใบ")
        input("\n  กด Enter เพื่อเริ่ม...")

        winner: Optional[Player] = None

        while winner is None:
            p      = self.players[self.current]
            result = self._prompt(p)

            if result == 'KNOCK':
                specials = find_specials(p.hand)
                header(f"★ {p.name} น็อก! ★")
                for name, mult, cards in specials:
                    print(f"   {name}  (x{mult})  :  {' '.join(str(c) for c in cards)}")
                winner = p
                self._pay(p, specials)

            elif result == 'PASS':
                self.passes += 1
                print(f"  {p.name} : ผ่าน")
                if self.passes >= self.n - 1:
                    print("  ทุกคนผ่าน → เคลียร์โต๊ะ")
                    self.table  = []
                    self.passes = 0

            else:
                cards = result
                p.remove(cards)
                self.table  = cards
                self.passes = 0
                ht = classify(cards)
                type_names = {
                    'SINGLE':'ใบเดียว','PAIR':'คู่','TRIPLE':'ตอง',
                    'QUAD':'ตอง4','STR3':'เรียง3','STR4':'เรียง4'
                }
                print(f"  {p.name} ลง : {' '.join(str(c) for c in cards)}  [{type_names.get(ht,ht)}]")
                if not p.hand:
                    header(f"★ {p.name} หมดไพ่!  ชนะ! ★")
                    winner = p
                    self._pay(p)

            if winner is None:
                self.current = (self.current + 1) % self.n

        return winner

    # ── วนเกม ────────────────────────────────
    def run(self):
        clear()
        print(SEP2)
        print("  ██████╗  ██████╗ ██╗   ██╗    ██╗      █████╗  ██████╗ ")
        print("  ██╔══██╗██╔═══██╗╚██╗ ██╔╝    ██║     ██╔══██╗██╔═══██╗")
        print("  ██████╔╝██║   ██║ ╚████╔╝     ██║     ███████║██║   ██║")
        print("  ██╔══██╗██║   ██║  ╚██╔╝      ██║     ██╔══██║██║   ██║")
        print("  ██████╔╝╚██████╔╝   ██║       ███████╗██║  ██║╚██████╔╝")
        print("  ╚═════╝  ╚═════╝    ╚═╝       ╚══════╝╚═╝  ╚═╝ ╚═════╝ ")
        print(SEP2)
        print()

        round_num = 1
        while True:
            print(f"\n  ═══ รอบที่ {round_num} ═══")
            self.play_round()
            round_num += 1

            print()
            divider()
            print("  ชิปปัจจุบัน:")
            for p in sorted(self.players, key=lambda x: x.chips, reverse=True):
                bar = '█' * min(20, max(0, p.chips // 500))
                print(f"  {p.name:12s} {p.chips:>8,}  {bar}")
            divider()

            again = input("\n  เล่นอีกรอบ? (y/n) : ").strip().lower()
            if again != 'y':
                break

        header("จบเกม  —  ผลสุดท้าย")
        for i, p in enumerate(sorted(self.players, key=lambda x: x.chips, reverse=True), 1):
            medal = ['🥇','🥈','🥉'][i-1] if i <= 3 else f"{i}."
            print(f"  {medal}  {p.name:12s}  {p.chips:>8,} ชิป")
        print()


# ─────────────────────────────────────────
#  จุดเริ่มต้น
# ─────────────────────────────────────────
def main():
    print("╔══════════════════════════════════════╗")
    print("║         โคยลาว  —  Koi Lao           ║")
    print("╚══════════════════════════════════════╝\n")

    while True:
        try:
            n = int(input("จำนวนผู้เล่น (2-4) : "))
            if 2 <= n <= 4:
                break
            print("กรุณาใส่ 2-4")
        except ValueError:
            print("กรุณาใส่ตัวเลข")

    players = []
    for i in range(n):
        name = input(f"ชื่อผู้เล่น {i+1} : ").strip() or f"ผู้เล่น{i+1}"
        players.append(Player(name, chips=10_000))

    while True:
        try:
            bet_input = input("เดิมพันต่อใบ (Enter = 250) : ").strip()
            bet = int(bet_input) if bet_input else 250
            if bet > 0:
                break
            print("เดิมพันต้องมากกว่า 0")
        except ValueError:
            print("กรุณาใส่ตัวเลข")

    KoiLaoGame(players, bet).run()


if __name__ == '__main__':
    main()
