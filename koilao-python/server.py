#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
โกยลาว - Web Multiplayer Server
"""
import sys, os
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import uuid
import threading
from flask import Flask, render_template, request
from flask_socketio import SocketIO, join_room as sio_join, emit
from koi_lao import Card, Deck, classify, beats, find_specials

TURN_TIMEOUT = 30

app    = Flask(__name__)
app.config['SECRET_KEY'] = 'koilao-2025'
sio    = SocketIO(app, cors_allowed_origins='*', async_mode='threading')
rooms: dict = {}   # room_id -> GameRoom

TYPE_TH = {
    'SINGLE': 'ใบเดียว', 'PAIR': 'คู่', 'TRIPLE': 'ตอง',
    'QUAD': 'ตอง 4', 'STR3': 'เรียง 3', 'STR4': 'เรียง 4',
}


# ─────────────────────────────────────────────────────────────
#  GameRoom
# ─────────────────────────────────────────────────────────────
class GameRoom:
    def __init__(self, room_id: str, host_sid: str, bet: int = 250):
        self.room_id   = room_id
        self.host_sid  = host_sid
        self.bet       = bet
        self.players   = []   # {sid, name, hand, chips, played}
        self.phase     = 'lobby'   # lobby | playing | round_end
        self.table     = []
        self.passes    = 0
        self.current   = 0
        self.log       = []
        self._timer: threading.Timer | None = None

    # ── timer ────────────────────────────────
    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def start_turn_timer(self):
        self._cancel_timer()
        if self.phase != 'playing' or not self.players:
            return
        room_id = self.room_id

        def auto_pass():
            if self.phase != 'playing' or not self.players:
                return
            p = self.players[self.current]
            self._log(f"{p['name']} หมดเวลา — ผ่านอัตโนมัติ")
            self.passes += 1
            if self.passes >= len(self.players) - 1:
                self.table  = []
                self.passes = 0
                self._log("ทุกคนผ่าน — เคลียร์โต๊ะ")
            self._next_turn()
            _broadcast(room_id)
            self.start_turn_timer()

        self._timer = threading.Timer(TURN_TIMEOUT, auto_pass)
        self._timer.daemon = True
        self._timer.start()

    # ── helpers ──────────────────────────────
    def _log(self, msg: str):
        self.log.append(msg)
        if len(self.log) > 40:
            self.log.pop(0)

    def _get(self, sid):
        for p in self.players:
            if p['sid'] == sid:
                return p
        return None

    def _sc(self, card: Card):
        return {'rank': card.rank, 'suit': card.suit, 'color': card.color}

    # ── lobby ────────────────────────────────
    def add_player(self, sid: str, name: str) -> bool:
        if len(self.players) >= 4 or self.phase != 'lobby':
            return False
        self.players.append({'sid': sid, 'name': name,
                             'hand': [], 'chips': 10_000, 'played': 0})
        return True

    def remove_player(self, sid: str):
        self.players = [p for p in self.players if p['sid'] != sid]
        if self.players and self.host_sid == sid:
            self.host_sid = self.players[0]['sid']

    # ── round setup ──────────────────────────
    def start_round(self) -> bool:
        if len(self.players) < 2:
            return False
        deck = Deck()
        n    = len(self.players)
        each = min(9, 52 // n)
        self.table   = []
        self.passes  = 0
        self.phase   = 'playing'
        self.log     = []

        for p in self.players:
            p['hand']   = sorted(deck.deal(each), key=lambda c: (c.sv, c.rv))
            p['played'] = 0

        self.current = 0
        for i, p in enumerate(self.players):
            if any(c.rank == '3' and c.suit == '♣' for c in p['hand']):
                self.current = i
                break
        self.start_turn_timer()
        return True

    # ── play action ──────────────────────────
    def do_play(self, sid: str, indices: list):
        p = self._get(sid)
        if not p or self.players[self.current]['sid'] != sid:
            return {'ok': False, 'msg': 'ไม่ใช่ตาของคุณ'}

        if not all(0 <= i < len(p['hand']) for i in indices):
            return {'ok': False, 'msg': 'หมายเลขไพ่ไม่ถูกต้อง'}

        sel  = [p['hand'][i] for i in indices]
        ht   = classify(sel)
        if ht is None:
            return {'ok': False, 'msg': 'ไพ่ที่เลือกไม่ถูกกฎ'}
        if not beats(self.table, sel):
            return {'ok': False, 'msg': 'ไม่สามารถชนะไพ่บนโต๊ะได้'}

        for c in sel:
            p['hand'].remove(c)
        p['hand'] = sorted(p['hand'], key=lambda c: (c.sv, c.rv))
        p['played'] += len(sel)
        self.table    = sel
        self.passes   = 0

        self._log(f"{p['name']} ลง {' '.join(str(c) for c in sel)} [{TYPE_TH.get(ht,ht)}]")

        if not p['hand']:
            return self._end_round(p)

        self._next_turn()
        self.start_turn_timer()
        return {'ok': True, 'action': 'played', 'cards': [self._sc(c) for c in sel], 'type': TYPE_TH.get(ht,ht)}

    def do_pass(self, sid: str):
        p = self._get(sid)
        if not p or self.players[self.current]['sid'] != sid:
            return {'ok': False, 'msg': 'ไม่ใช่ตาของคุณ'}

        self.passes += 1
        self._log(f"{p['name']} ผ่าน")

        cleared = False
        if self.passes >= len(self.players) - 1:
            self.table  = []
            self.passes = 0
            cleared     = True
            self._log("ทุกคนผ่าน — เคลียร์โต๊ะ")

        self._next_turn()
        self.start_turn_timer()
        return {'ok': True, 'action': 'pass', 'cleared': cleared}

    def do_knock(self, sid: str):
        p       = self._get(sid)
        if not p:
            return {'ok': False, 'msg': 'ไม่พบผู้เล่น'}

        specials = find_specials(p['hand'])
        if not specials:
            return {'ok': False, 'msg': 'ไม่มีไพ่พิเศษในมือ'}

        self._log(f"★ {p['name']} น็อก! มีไพ่พิเศษ {len(specials)} ชั้น")
        return self._end_round(p, specials=specials)

    # ── internals ────────────────────────────
    def _next_turn(self):
        self.current = (self.current + 1) % len(self.players)

    def _end_round(self, winner, specials=None):
        self._cancel_timer()
        self.phase = 'round_end'
        payments   = []
        tiers      = len(specials) if specials else 0
        total_won  = 0

        for p in self.players:
            if p is winner:
                continue
            left       = len(p['hand'])
            short_play = p['played'] < 2

            if specials:
                if tiers == 1:
                    mult = specials[0][1]
                    amt  = self.bet * mult * left
                    note = f"×{mult}"
                    if short_play:
                        amt  = int(amt * 2 * 1.05)
                        note += " ×เบิ้ล +5%"
                else:
                    amt  = self.bet * tiers * left
                    note = f"×{tiers}ชั้น"
                    if short_play:
                        amt  = int(amt * 1.05)
                        note += " +5%"
            else:
                amt  = self.bet * left
                note = "×1"
                if short_play:
                    amt  = int(amt * 2 * 1.05)
                    note += " ×เบิ้ล +5%"

            p['chips']  -= amt
            total_won   += amt
            payments.append({'name': p['name'], 'amount': amt, 'note': note, 'cards_left': left})
            self._log(f"{p['name']} จ่าย {amt:,} ({note}, ไพ่เหลือ {left} ใบ)")

        winner['chips'] += total_won
        self._log(f"{winner['name']} ได้รับ +{total_won:,} ชิป")

        return {
            'ok': True, 'action': 'round_end',
            'winner': winner['name'],
            'total_won': total_won,
            'payments': payments,
            'specials': [{'name': s[0], 'mult': s[1], 'cards': [self._sc(c) for c in s[2]]} for s in (specials or [])],
            'chips': {p['name']: p['chips'] for p in self.players},
        }

    # ── state broadcast ──────────────────────
    def state_for(self, sid: str) -> dict:
        me = self._get(sid)
        return {
            'room_id':  self.room_id,
            'phase':    self.phase,
            'bet':      self.bet,
            'host':     next((p['name'] for p in self.players if p['sid'] == self.host_sid), ''),
            'players':  [
                {
                    'name':       p['name'],
                    'chips':      p['chips'],
                    'card_count': len(p['hand']),
                    'is_current': i == self.current,
                    'is_me':      p['sid'] == sid,
                }
                for i, p in enumerate(self.players)
            ],
            'my_hand':  [self._sc(c) for c in (me['hand'] if me else [])],
            'table':    [self._sc(c) for c in self.table],
            'current_player': self.players[self.current]['name'] if self.phase == 'playing' and self.players else '',
            'is_my_turn':     self.phase == 'playing' and bool(me) and self.players[self.current]['sid'] == sid,
            'log':            self.log[-15:],
            'specials_preview': [s[0] for s in find_specials(me['hand'])] if me else [],
            'turn_timeout':   TURN_TIMEOUT,
        }


# ─────────────────────────────────────────────────────────────
#  Routes
# ─────────────────────────────────────────────────────────────
@app.route('/')
def index():
    return render_template('index.html')


# ─────────────────────────────────────────────────────────────
#  Socket events
# ─────────────────────────────────────────────────────────────
def _broadcast(room_id: str):
    room = rooms.get(room_id)
    if not room:
        return
    for p in room.players:
        sio.emit('state', room.state_for(p['sid']), to=p['sid'])


@sio.on('create_room')
def on_create(data):
    name    = str(data.get('name', 'ผู้เล่น'))[:20]
    bet     = max(1, int(data.get('bet', 250)))
    room_id = uuid.uuid4().hex[:6].upper()
    room    = GameRoom(room_id, request.sid, bet)
    rooms[room_id] = room
    room.add_player(request.sid, name)
    sio_join(room_id)
    emit('joined', {'room_id': room_id})
    _broadcast(room_id)


@sio.on('join_room')
def on_join(data):
    room_id = str(data.get('room_id', '')).upper()
    name    = str(data.get('name', 'ผู้เล่น'))[:20]
    room    = rooms.get(room_id)
    if not room:
        emit('error', {'msg': f'ไม่พบห้อง {room_id}'})
        return
    if not room.add_player(request.sid, name):
        emit('error', {'msg': 'ห้องเต็มหรือเกมเริ่มแล้ว'})
        return
    sio_join(room_id)
    emit('joined', {'room_id': room_id})
    _broadcast(room_id)


@sio.on('start_game')
def on_start(data):
    room_id = str(data.get('room_id', ''))
    room    = rooms.get(room_id)
    if not room or room.host_sid != request.sid:
        emit('error', {'msg': 'เฉพาะ host เท่านั้นที่เริ่มเกมได้'})
        return
    if not room.start_round():
        emit('error', {'msg': 'ต้องมีผู้เล่นอย่างน้อย 2 คน'})
        return
    _broadcast(room_id)


@sio.on('play_cards')
def on_play(data):
    room_id = str(data.get('room_id', ''))
    indices = data.get('indices', [])
    room    = rooms.get(room_id)
    if not room:
        return
    res = room.do_play(request.sid, indices)
    if not res['ok']:
        emit('error', {'msg': res['msg']})
        return
    _broadcast(room_id)
    if res.get('action') == 'round_end':
        sio.emit('round_end', res, to=room_id)


@sio.on('pass_turn')
def on_pass(data):
    room_id = str(data.get('room_id', ''))
    room    = rooms.get(room_id)
    if not room:
        return
    res = room.do_pass(request.sid)
    if not res['ok']:
        emit('error', {'msg': res['msg']})
        return
    _broadcast(room_id)


@sio.on('knock')
def on_knock(data):
    room_id = str(data.get('room_id', ''))
    room    = rooms.get(room_id)
    if not room:
        return
    res = room.do_knock(request.sid)
    if not res['ok']:
        emit('error', {'msg': res['msg']})
        return
    _broadcast(room_id)
    sio.emit('round_end', res, to=room_id)


@sio.on('next_round')
def on_next(data):
    room_id = str(data.get('room_id', ''))
    room    = rooms.get(room_id)
    if not room or room.host_sid != request.sid:
        return
    room.start_round()
    _broadcast(room_id)


@sio.on('disconnect')
def on_disconnect():
    sid = request.sid
    for room_id, room in list(rooms.items()):
        if room._get(sid):
            name = room._get(sid)['name']
            room.remove_player(sid)
            room._log(f"{name} ออกจากห้อง")
            if not room.players:
                del rooms[room_id]
            else:
                _broadcast(room_id)
            break


# ─────────────────────────────────────────────────────────────
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print(f"\n  โกยลาว Server → http://localhost:{port}\n")
    sio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True)
