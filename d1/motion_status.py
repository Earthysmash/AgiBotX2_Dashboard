"""Local dashboard interlock and robot-side SDK reports (not odometry)."""
import math
import threading
import time

ZERO = (0.0, 0.0, 0.0)
TELEOP_LIMITS = (1.0, 1.0, 1.0)
TELEOP_TTL = 0.35


class MotionStatus:
    def __init__(self):
        self.lock = threading.RLock()
        self.at = None
        self.requested = False
        self.teleop_command = list(ZERO)
        self.teleop_at = None
        self.stand_request_id = 0
        self.selected_mode = 'follow'
        self.special_action = 'idle'
        self.special_request_id = 0
        self.special_request = None
        self.special_ack_id = 0
        self.special_action_error = ''
        self.report = dict(state='OFFLINE', command=[0, 0, 0], error='', mode='follow', robot_mode=None)

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            online = self.at is not None and now - self.at <= 1
            if not online:
                self.requested = False
                self.teleop_command, self.teleop_at = list(ZERO), None
            teleop_age = None if self.teleop_at is None else max(0, now-self.teleop_at)
            teleop_active = bool(self.requested and online and teleop_age is not None and
                                 teleop_age <= TELEOP_TTL)
            return dict(self.report, online=online, requested=self.requested,
                        state=self.report['state'] if online else 'OFFLINE',
                        selected_mode=self.selected_mode,
                        selectable=bool(self.report.get('selectable', False)),
                        stand_request_id=self.stand_request_id,
                        special_action=self.special_action,
                        special_request_id=self.special_request_id,
                        special_request=self.special_request,
                        special_ack_id=self.special_ack_id,
                        special_action_error=self.special_action_error,
                        teleop_command=list(self.teleop_command) if teleop_active else list(ZERO),
                        teleop_active=teleop_active, teleop_age_seconds=teleop_age)

    def heartbeat(self, data, now=None):
        state, command = data.get('state'), data.get('command')
        if state not in ('READY', 'ACTIVE', 'STANDING', 'WAITING', 'STOPPED', 'FAULT'):
            raise ValueError('Invalid bridge state')
        mode = data.get('mode', 'follow')
        selectable = data.get('selectable', False)
        robot_mode = data.get('robot_mode')
        if mode not in ('follow', 'teleop') or type(selectable) is not bool:
            raise ValueError('Invalid bridge mode')
        if robot_mode is not None and (type(robot_mode) is not int or robot_mode not in (0, 1, 10, 18, 21, 51)):
            raise ValueError('Invalid robot control mode')
        if (not isinstance(command, list) or len(command) != 3 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in command)):
            raise ValueError('Invalid velocity report')
        with self.lock:
            now_value = time.monotonic() if now is None else now
            bridge_was_online = self.at is not None and now_value - self.at <= 1
            self.snapshot(now)  # Expired bridges must be explicitly rearmed.
            if self.report.get('mode') != mode:
                self.requested = False
                self.teleop_command, self.teleop_at = list(ZERO), None
            if not selectable or not bridge_was_online:
                self.selected_mode = mode
            self.at = time.monotonic() if now is None else now
            action_state = data.get('special_action')
            if action_state is not None:
                if action_state not in ('idle', 'pending', 'two_leg_active',
                                        'backflip_waiting_recovery', 'jump_waiting_recovery', 'two_leg_waiting_recovery',
                                        'recovering', 'recovery_failed', 'error'):
                    raise ValueError('Invalid special action state')
            ack_id = data.get('special_ack_id')
            if ack_id is not None:
                if type(ack_id) is not int or ack_id < 0:
                    raise ValueError('Invalid special action acknowledgment')
                self.special_ack_id = max(self.special_ack_id, ack_id)
                if self.special_request_id <= self.special_ack_id:
                    self.special_request = None
            if action_state is not None and (self.special_request is None or
                                             self.special_ack_id >= self.special_request_id):
                self.special_action = action_state
            self.special_action_error = str(data.get('special_action_error', self.special_action_error))[:300]
            self.report = dict(state=state, command=command,
                               error=str(data.get('error', ''))[:300], mode=mode,
                               robot_mode=robot_mode, selectable=selectable)
            if state in ('WAITING', 'FAULT', 'STOPPED'):
                self.requested = False
                self.teleop_command, self.teleop_at = list(ZERO), None
            return self.snapshot(now)

    def teleop(self, data, now=None):
        if data.get('action') == 'motion':
            return self.request_special(data.get('motion'), now)
        if data.get('action') == 'stand':
            with self.lock:
                state = self.snapshot(now)
                if (state['selected_mode'] != 'teleop' or state['mode'] != 'teleop' or
                        not state['online'] or state['state'] != 'READY' or state['requested']):
                    raise ValueError('Disarm teleop and wait for a READY bridge before standing')
                if state['special_action'] != 'idle':
                    raise ValueError('Use the special-motion recovery action to leave the current SDK action state')
                if self.report.get('robot_mode') != 0:
                    raise ValueError('Stand command only allowed while robot mode is damping (0); robot must be stopped and teleop disarmed')
                self.stand_request_id += 1
                return self.snapshot(now)
        deadman, command = data.get('deadman'), data.get('command')
        if type(deadman) is not bool:
            raise ValueError('deadman must be boolean')
        if (not isinstance(command, list) or len(command) != 3 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in command)):
            raise ValueError('command must contain three finite velocities')
        if any(abs(v) > limit for v, limit in zip(command, TELEOP_LIMITS)):
            raise ValueError('velocity exceeds teleop limits')
        with self.lock:
            state = self.snapshot(now)
            if state['special_action'] != 'idle':
                self.teleop_command, self.teleop_at = list(ZERO), None
                raise ValueError('Teleop velocity is locked while a special SDK motion is active')
            if state['selected_mode'] != 'teleop' or state['mode'] != 'teleop':
                raise ValueError('Robot bridge is not running in teleop mode')
            if not state['online'] or not state['requested']:
                self.teleop_command, self.teleop_at = list(ZERO), None
                raise ValueError('Enable teleop while the bridge is READY before moving')
            if not deadman:
                self.teleop_command, self.teleop_at = list(ZERO), None
            else:
                self.teleop_command = list(command)
                self.teleop_at = time.monotonic() if now is None else now
            return self.snapshot(now)

    def request_special(self, motion, now=None):
        allowed = ('two_leg_stand', 'cancel_two_leg', 'jump', 'backflip', 'recover_stand')
        if motion not in allowed:
            raise ValueError('Unknown special motion')
        with self.lock:
            state = self.snapshot(now)
            if (state['selected_mode'] != 'teleop' or state['mode'] != 'teleop' or
                    not state['online'] or state['state'] != 'READY'):
                raise ValueError('Special motions require Teleop selected and bridge READY')
            if any(self.report.get('command', ZERO)) or state['teleop_active']:
                raise ValueError('Release all Teleop inputs and wait for zero velocity before a special motion; no motion was started')
            if self.special_request is not None or self.special_action == 'pending':
                raise ValueError('A special motion is already queued')
            if motion in ('jump', 'backflip', 'two_leg_stand'):
                if self.special_action != 'idle' or self.report.get('robot_mode') != 1:
                    raise ValueError('Jump/backflip/two-leg stand require an idle bridge and robot standing mode 1')
            elif motion == 'cancel_two_leg':
                if self.special_action != 'two_leg_active':
                    raise ValueError('Two-leg stand is not active')
            elif motion == 'recover_stand':
                if (self.special_action not in ('backflip_waiting_recovery', 'jump_waiting_recovery', 'two_leg_waiting_recovery',
                                                'recovery_failed') or
                        self.report.get('robot_mode') not in (0, 1, 21)):
                    raise ValueError('Recovery requires a completed special motion and robot mode 0, 1, or 21')
            # A motion key pressed while Teleop is enabled first disarms the deadman.
            self.requested = False
            self.teleop_command, self.teleop_at = list(ZERO), None
            self.special_request_id += 1
            self.special_request = motion
            self.special_action = 'pending'
            self.special_action_error = ''
            return self.snapshot(now)

    def take_stand_request_id(self):
        with self.lock:
            return self.stand_request_id

    def control(self, action, now=None, mode=None):
        with self.lock:
            state = self.snapshot(now)
            if action == 'stop':
                self.requested = False
                self.teleop_command, self.teleop_at = list(ZERO), None
            elif action == 'select_mode':
                if mode not in ('follow', 'teleop'):
                    raise ValueError('Expected follow or teleop mode')
                if (not state['online'] or not state['selectable'] or state['state'] != 'READY' or
                        any(self.report.get('command', ZERO)) or state['special_action'] != 'idle'):
                    raise ValueError('Mode selection requires a stopped selectable bridge in READY state')
                if self.requested:
                    raise ValueError('Stop and disarm motion before switching modes')
                self.selected_mode = mode
                self.teleop_command, self.teleop_at = list(ZERO), None
            elif action == 'start':
                if not state['online'] or state['state'] not in ('READY', 'ACTIVE'):
                    raise ValueError('Robot bridge is not ready. Start or restart robot_follow.py.')
                if state['special_action'] != 'idle':
                    raise ValueError('Finish or recover the special motion before enabling Teleop/Follow')
                active_mode = state['selected_mode'] if state['selectable'] else state['mode']
                allowed_modes = (1, 18) if active_mode == 'teleop' else (1,)
                if self.report.get('robot_mode') not in allowed_modes:
                    raise ValueError(f'Cannot enable motion while robot mode is {self.report.get("robot_mode")!r}; expected {allowed_modes}')
                if state['selectable'] and state['mode'] != active_mode:
                    raise ValueError('Wait for the robot bridge to switch to the selected mode')
                self.requested = True
            else:
                raise ValueError('Expected start or stop')
            return self.snapshot(now)


def register_motion(app, motion):
    from flask import jsonify, request

    @app.get('/api/motion')
    def status():
        return jsonify(motion.snapshot())

    @app.post('/api/motion')
    def control():
        if request.headers.get('X-D1-Motion') != '1':
            return jsonify(error='Missing motion control header'), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Expected JSON object'), 400
        try:
            if data.get('action') == 'heartbeat':
                return jsonify(motion.heartbeat(data))
            return jsonify(motion.control(data.get('action'), mode=data.get('mode')))
        except ValueError as exc:
            return jsonify(error=str(exc)), 409

    @app.get('/api/teleop')
    def teleop_status():
        return jsonify(motion.snapshot())

    @app.post('/api/teleop')
    def teleop_command():
        if request.headers.get('X-D1-Motion') != '1':
            return jsonify(error='Missing motion control header'), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Expected JSON object'), 400
        try:
            return jsonify(motion.teleop(data))
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
