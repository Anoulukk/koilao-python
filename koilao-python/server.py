#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
โคยลาว - Web Multiplayer Server
"""
import sys, os
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import random
import threading
from flask import Flask, render_template, request
from flask_socketio import SocketIO, join_room as sio_join, emit
from koi_lao import Card, Deck, classify, beats, find_specials

TURN_TIMEOUT      = 20
DC_AUTO_PASS_SECS = 4    # fast auto-pass when player is disconnected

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
    def __init__(self, room_id: str, host_sid: str, bet: int = 250,
                 max_players: int = 4, cards_per_player: int = None):
        self.room_id          = room_id
        self.host_sid         = host_sid
        self.bet              = bet
        self.max_players      = max(2, min(5, max_players))
        self.cards_per_player = cards_per_player
        self.players          = []   # {sid, name, hand, chips, played, disconnected}
        self.phase            = 'lobby'
        self.table            = []
        self.passes           = 0
        self.current          = 0
        self.log              = []
        self.knock_enabled    = True
        self.round_id         = 0
        self.kick_votes       = {}   # player_name -> set of voter sids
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
        cur_p   = self.players[self.current]
        timeout = DC_AUTO_PASS_SECS if cur_p.get('disconnected') else TURN_TIMEOUT

        def auto_pass():
            if self.phase != 'playing' or not self.players:
                return
            p = self.players[self.current]
            self._log(f"{p['name']} {'(หลุด) ' if p.get('disconnected') else ''}หมดเวลา — ผ่านอัตโนมัติ")
            self.passes += 1
            if self.passes >= len(self.players) - 1:
                self.table  = []
                self.passes = 0
                self._log("ทุกคนผ่าน — เคลียร์โต๊ะ")
            self._next_turn()
            _broadcast(room_id)
            self.start_turn_timer()

        self._timer = threading.Timer(timeout, auto_pass)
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

    def _get_by_name(self, name):
        for p in self.players:
            if p['name'] == name:
                return p
        return None

    def _sc(self, card: Card):
        return {'rank': card.rank, 'suit': card.suit, 'color': card.color}

    # ── lobby / joining ──────────────────────
    def add_player(self, sid: str, name: str) -> bool:
        if len(self.players) >= self.max_players:
            return False
        if self.phase not in ('lobby', 'round_end'):
            return False
        self.players.append({'sid': sid, 'name': name,
                             'hand': [], 'chips': 10_000, 'played': 0,
                             'disconnected': False})
        return True

    def remove_player(self, sid: str):
        self.players = [p for p in self.players if p['sid'] != sid]
        if self.players and self.host_sid == sid:
            self.host_sid = self.players[0]['sid']

    def reconnect_player(self, sid: str, name: str) -> bool:
        """Return True if name matched a disconnected player and session was restored."""
        for p in self.players:
            if p['name'] == name and p.get('disconnected'):
                p['sid']          = sid
                p['disconnected'] = False
                # clear any kick votes for this player since they reconnected
                self.kick_votes.pop(name, None)
                self._log(f"{name} กลับเข้าเกม")
                return True
        return False

    # ── round setup ──────────────────────────
    def start_round(self) -> bool:
        # remove players who are still disconnected at round start
        self.players = [p for p in self.players if not p.get('disconnected')]
        if len(self.players) < 2:
            return False

        deck = Deck()
        n    = len(self.players)
        if self.cards_per_player:
            each = max(1, min(self.cards_per_player, 52 // n))
        elif n == 5:
            each = 10
        elif n == 4:
            each = 13
        else:
            each = min(13, 52 // n)

        self.table         = []
        self.passes        = 0
        self.phase         = 'playing'
        self.log           = []
        self.knock_enabled = (each <= 13)
        self.kick_votes    = {}
        self.round_id     += 1

        for p in self.players:
            p['hand']         = sorted(deck.deal(each), key=lambda c: (c.sv, c.rv))
            p['played']       = 0
            p['disconnected'] = False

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
            # last card(s) all 2s → player LOSES
            if all(c.rank == '2' for c in sel):
                return self._end_round_loser(p)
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
        p = self._get(sid)
        if not p or self.players[self.current]['sid'] != sid:
            return {'ok': False, 'msg': 'ไม่ใช่ตาของคุณ'}
        if not self.knock_enabled:
            return {'ok': False, 'msg': 'ไม่อนุญาตน็อกเมื่อแจกไพ่มากกว่า 13 ใบ'}

        specials = find_specials(p['hand'])
        if not specials:
            return {'ok': False, 'msg': 'ไม่มีไพ่พิเศษในมือ'}

        self._log(f"★ {p['name']} น็อก! มีไพ่พิเศษ {len(specials)} ชั้น")
        return self._end_round(p, specials=specials)

    # ── vote kick ────────────────────────────
    def do_vote_kick(self, voter_sid: str, target_name: str):
        voter  = self._get(voter_sid)
        target = self._get_by_name(target_name)
        if not voter or not target or not target.get('disconnected'):
            return False

        if target_name not in self.kick_votes:
            self.kick_votes[target_name] = set()
        self.kick_votes[target_name].add(voter_sid)

        active  = [p for p in self.players if not p.get('disconnected')]
        needed  = max(1, len(active) // 2 + 1)
        votes   = len(self.kick_votes[target_name])

        self._log(f"โหวตเตะ {target_name}: {votes}/{needed}")

        if votes >= needed:
            self.players = [p for p in self.players if p['name'] != target_name]
            self.kick_votes.pop(target_name, None)
            self._log(f"{target_name} ถูกโหวตเตะออกจากเกม")
            if self.current >= len(self.players):
                self.current = 0
            return True
        return True   # vote recorded, not yet kicked

    # ── internals ────────────────────────────
    def _next_turn(self):
        self.current = (self.current + 1) % len(self.players)

    def _end_round(self, winner, specials=None):
        self._cancel_timer()
        self.phase = 'round_end'
        payments   = []
        tiers      = len(specials) if specials else 0
        total_won  = 0

        anyone_played = any(p['played'] >= 2 for p in self.players if p is not winner)

        for p in self.players:
            if p is winner:
                continue
            left       = len(p['hand'])
            short_play = anyone_played and p['played'] < 2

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
            'loser_lost': False,
            'total_won': total_won,
            'payments': payments,
            'specials': [{'name': s[0], 'mult': s[1], 'cards': [self._sc(c) for c in s[2]]} for s in (specials or [])],
            'chips': {p['name']: p['chips'] for p in self.players},
        }

    def _end_round_loser(self, loser):
        """Player played last card(s) as 2 — they lose and pay everyone."""
        self._cancel_timer()
        self.phase   = 'round_end'
        payments     = []
        total_lost   = 0

        for p in self.players:
            if p is loser:
                continue
            left = max(1, len(p['hand']))
            amt  = self.bet * left
            p['chips']  += amt
            total_lost  += amt
            payments.append({'name': p['name'], 'amount': amt, 'note': 'ผู้แพ้จ่าย', 'cards_left': left})
            self._log(f"{p['name']} รับ {amt:,}")

        loser['chips'] -= total_lost
        self._log(f"★ {loser['name']} แพ้! ลง 2 ใบสุดท้าย — จ่าย {total_lost:,} ชิป")

        # display winner = player with fewest cards (most advanced)
        others = [p for p in self.players if p is not loser]
        display_winner = min(others, key=lambda p: len(p['hand']))['name'] if others else loser['name']

        return {
            'ok': True, 'action': 'round_end',
            'winner': display_winner,
            'loser': loser['name'],
            'loser_lost': True,
            'total_won': total_lost,
            'payments': payments,
            'specials': [],
            'chips': {p['name']: p['chips'] for p in self.players},
        }

    # ── state broadcast ──────────────────────
    def state_for(self, sid: str) -> dict:
        me = self._get(sid)
        active = [p for p in self.players if not p.get('disconnected')]
        return {
            'room_id':  self.room_id,
            'phase':    self.phase,
            'bet':      self.bet,
            'round_id': self.round_id,
            'host':     next((p['name'] for p in self.players if p['sid'] == self.host_sid), ''),
            'players':  [
                {
                    'name':         p['name'],
                    'chips':        p['chips'],
                    'card_count':   len(p['hand']),
                    'is_current':   i == self.current,
                    'is_me':        p['sid'] == sid,
                    'disconnected': p.get('disconnected', False),
                    'kick_votes':   len(self.kick_votes.get(p['name'], set())),
                    'kick_needed':  max(1, len(active) // 2 + 1),
                    'i_voted_kick': sid in self.kick_votes.get(p['name'], set()),
                }
                for i, p in enumerate(self.players)
            ],
            'my_hand':          [self._sc(c) for c in (me['hand'] if me else [])],
            'table':            [self._sc(c) for c in self.table],
            'current_player':   self.players[self.current]['name'] if self.phase == 'playing' and self.players else '',
            'is_my_turn':       self.phase == 'playing' and bool(me) and self.players[self.current]['sid'] == sid,
            'log':              self.log[-15:],
            'specials_preview': [s[0] for s in find_specials(me['hand'])] if me else [],
            'turn_timeout':     TURN_TIMEOUT,
            'max_players':      self.max_players,
            'knock_enabled':    self.knock_enabled,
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
        if not p.get('disconnected'):
            sio.emit('state', room.state_for(p['sid']), to=p['sid'])


@sio.on('create_room')
def on_create(data):
    name        = str(data.get('name', 'ผู้เล่น'))[:20]
    bet         = max(1, int(data.get('bet', 250)))
    max_players = max(2, min(5, int(data.get('max_players', 4))))
    cpp_raw     = data.get('cards_per_player')
    cpp         = int(cpp_raw) if cpp_raw else None
    room_id     = str(random.randint(1000, 9999))
    room        = GameRoom(room_id, request.sid, bet, max_players, cpp)
    rooms[room_id] = room
    room.add_player(request.sid, name)
    sio_join(room_id)
    emit('joined', {'room_id': room_id})
    _broadcast(room_id)


@sio.on('join_room')
def on_join(data):
    room_id = str(data.get('room_id', ''))
    name    = str(data.get('name', 'ผู้เล่น'))[:20]
    room    = rooms.get(room_id)
    if not room:
        emit('error', {'msg': f'ไม่พบห้อง {room_id}'})
        return

    # try reconnect first
    if room.reconnect_player(request.sid, name):
        sio_join(room_id)
        emit('joined', {'room_id': room_id})
        _broadcast(room_id)
        return

    if not room.add_player(request.sid, name):
        if room.phase == 'playing':
            emit('error', {'msg': 'เกมเริ่มแล้ว รอรอบหน้า'})
        else:
            emit('error', {'msg': 'ห้องเต็ม'})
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


@sio.on('vote_kick')
def on_vote_kick(data):
    room_id = str(data.get('room_id', ''))
    target  = str(data.get('target', ''))
    room    = rooms.get(room_id)
    if not room:
        return
    room.do_vote_kick(request.sid, target)
    _broadcast(room_id)


@sio.on('disconnect')
def on_disconnect(reason=None):
    sid = request.sid
    for room_id, room in list(rooms.items()):
        p = room._get(sid)
        if not p:
            continue
        name = p['name']
        if room.phase in ('playing', 'round_end'):
            # keep player in game, mark disconnected
            p['disconnected'] = True
            room._log(f"{name} หลุดจากเกม (รอกลับมา...)")
            # if it's their turn and game is playing, kick off fast auto-pass
            if room.phase == 'playing':
                idx = next((i for i,x in enumerate(room.players) if x is p), -1)
                if idx == room.current:
                    room.start_turn_timer()
            _broadcast(room_id)
        else:
            room.remove_player(sid)
            room._log(f"{name} ออกจากห้อง")
            if not room.players:
                del rooms[room_id]
            else:
                if room.current >= len(room.players):
                    room.current = 0
                _broadcast(room_id)
        break


# ─────────────────────────────────────────────────────────────
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print(f"\n  โคยลาว Server → http://localhost:{port}\n")
    sio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True)
