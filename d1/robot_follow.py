"""Run on D1: use person-follow or bounded PC teleop commands with the official SDK."""
import argparse
import importlib
import json
import math
import platform
import signal
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

ZERO = (0.0, 0.0, 0.0)
TELEOP_LIMITS = (1.0, 1.0, 1.0)
TELEOP_TTL = .35


def decision_reason(data, elapsed=0):
    if not data.get('motion_requested'):
        return 'PAUSED: dashboard permission is off'
    age = data.get('frame_age_seconds')
    if (type(age) not in (int, float) or not math.isfinite(age) or age < 0):
        return 'STOP: no valid frame timestamp'
    if data.get('stale', True) or age + elapsed > 1:
        return 'STOP: camera/inference data older than 1 second'
    if not data.get('target'):
        return 'STOP: no person detected'
    if data.get('suggestion') == 'HOLD':
        return 'HOLD: person box >=65% of image height (image heuristic, not measured distance)'
    return 'TARGET: ' + str(data.get('suggestion', 'UNKNOWN'))


def command_for(data, elapsed=0, speed=.15, turn=.2):
    """Reject missing, stale, or disabled detections; never reverse or strafe."""
    age = data.get('frame_age_seconds')
    if (not data.get('motion_requested') or data.get('stale', True) or
            not data.get('target') or type(age) not in (int, float) or
            not math.isfinite(age) or age < 0 or age + elapsed > 1.0):
        return ZERO
    return {'FORWARD': (speed, 0., 0.), 'TURN LEFT': (0., 0., turn),
            'TURN RIGHT': (0., 0., -turn)}.get(data.get('suggestion'), ZERO)


def teleop_command_for(data, elapsed=0):
    """Accept only a fresh, armed, deadman-held bounded command from the PC."""
    age = data.get('teleop_age_seconds')
    command = data.get('teleop_command')
    if (data.get('mode') != 'teleop' or not data.get('online') or
            not data.get('requested') or not data.get('teleop_active') or
            type(age) not in (int, float) or not math.isfinite(age) or
            age < 0 or age + elapsed > TELEOP_TTL or
            not isinstance(command, list) or len(command) != 3 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in command) or
            any(abs(v) > limit for v, limit in zip(command, TELEOP_LIMITS))):
        return ZERO
    return tuple(command)


def checked_move(app, command):
    try:
        result = app.move(*command)
    except Exception as exc:
        raise RuntimeError(f'SDK move call failed: {type(exc).__name__}: {exc}') from exc
    if result != 0:
        detail = f'0x{result:04X}' if type(result) is int else repr(result)
        raise RuntimeError(f'SDK move rejected: {result!r} ({detail}); check SDK control ownership / firmware')


def sdk_mode(app):
    try:
        return app.getCurrentCtrlmode()
    except Exception as exc:
        raise RuntimeError(f'SDK getCurrentCtrlmode failed: {type(exc).__name__}: {exc}') from exc


def sdk_connected(check):
    try:
        return bool(check())
    except Exception as exc:
        raise RuntimeError(f'SDK connection check failed: {type(exc).__name__}: {exc}') from exc


class Controller:
    def __init__(self, app, speed=.15, turn=.2):
        self.app, self.speed, self.turn = app, speed, turn
        self.mode = None
        self.last_command = ZERO
        self.move_sent = False

    def step(self, data, elapsed=0, mode='follow'):
        self.mode = sdk_mode(self.app)
        self.move_sent = False
        if self.mode == 0 and mode == 'follow' and not data.get('motion_requested'):
            self.last_command = ZERO
            return ZERO
        if self.mode == 0 and mode == 'teleop':
            command = teleop_command_for(data, elapsed)
            if any(command):
                raise RuntimeError('Robot is still in damping mode 0; refusing velocity until stand-up completes.')
            self.last_command = ZERO
            return ZERO
        if self.mode not in (1, 18):
            raise RuntimeError(f'Robot mode={self.mode!r}, expected standing=1 or moving=18. '
                               'Use remote to stand and select SDK control.')
        command = (teleop_command_for(data, elapsed) if mode == 'teleop' else
                   command_for(data, elapsed, self.speed, self.turn))
        if any(command) or any(self.last_command):
            checked_move(self.app, command)
            self.move_sent = True
        self.last_command = command
        return command

    def stop(self, force=False):
        if not force and not any(self.last_command):
            return ZERO
        if sdk_mode(self.app) not in (1, 18):
            return ZERO
        checked_move(self.app, ZERO)
        self.last_command = ZERO
        self.move_sent = True


def exchange(base, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = Request(base + path, data=body, headers={
        'Content-Type': 'application/json', 'X-D1-Motion': '1'})
    try:
        with urlopen(req, timeout=.3) as response:
            result = json.load(response)
    except Exception as exc:
        raise RuntimeError(f'Dashboard request {path} failed: {type(exc).__name__}: {exc}') from exc
    if not isinstance(result, dict):
        raise ValueError('Invalid dashboard response')
    return result


def load_sdk(root):
    if platform.system() != 'Linux' or sys.version_info[:2] != (3, 10):
        raise RuntimeError('Official SDK requires Linux Python 3.10; run this on the D1, not Windows.')
    arch = platform.machine().lower().replace('arm64', 'aarch64').replace('amd64', 'x86_64')
    folder = Path(root).expanduser().resolve() / 'lib' / 'zsl-1' / arch
    if not folder.is_dir():
        raise RuntimeError(f'SDK library directory missing: {folder}')
    sys.path.insert(0, str(folder))
    return importlib.import_module('mc_sdk_zsl_1_py').HighLevel()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sdk-root', required=True)
    p.add_argument('--dashboard', default='http://127.0.0.1:18080')
    p.add_argument('--local-ip', default='192.168.234.1')
    p.add_argument('--dog-ip', default='192.168.234.1')
    p.add_argument('--local-port', type=int, default=43988)
    p.add_argument('--enable-motion', action='store_true', help='Required: enable REAL movement')
    p.add_argument('--teleop', action='store_true', help='Read bounded PC joystick commands instead of following a person')
    p.add_argument('--selectable', action='store_true', help='Allow disarmed teleop/follow selection on the dashboard')
    p.add_argument('--speed', type=float, default=.15)
    p.add_argument('--turn-rate', type=float, default=.2)
    args = p.parse_args()
    if not args.enable_motion:
        p.error('Use --enable-motion to enable real robot movement; no SDK commands were sent.')
    if not (.05 <= args.speed <= .2 and .02 <= args.turn_rate <= .3):
        p.error('Speed must be 0.05..0.2 m/s and turn-rate 0.02..0.3 rad/s')
    if not args.dashboard.startswith('http://127.0.0.1:'):
        p.error('Use a loopback SSH reverse tunnel for --dashboard')
    app = None
    controller = None
    failed = False
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    try:
        # Dashboard/tunnel may not be ready yet; keep the SDK bridge alive and retry.
        initial_dashboard = {}
        try:
            initial_dashboard = exchange(args.dashboard, '/api/target')
        except Exception as exc:
            print(f'WAITING for dashboard/tunnel: {exc}', file=sys.stderr, flush=True)
        dashboard_seen = bool(initial_dashboard)
        app = load_sdk(args.sdk_root)
        app.initRobot(args.local_ip, args.local_port, args.dog_ip)
        # Python binding names have differed in vendor docs; inspect installed binding.
        check = getattr(app, 'checkConnect', None) or getattr(app, 'checkConnection', None)
        if check is None:
            raise RuntimeError('SDK lacks connection check; use the documented SDK release.')
        last_wait_log = 0
        accepted_modes = (0, 1, 18, 21) if args.teleop or args.selectable else (1, 18)
        while True:
            try:
                if not sdk_connected(check):
                    raise RuntimeError('SDK has not connected yet')
                robot_mode = sdk_mode(app)
                if robot_mode in accepted_modes:
                    break
                raise RuntimeError(f'Robot mode={robot_mode!r}; waiting for one of {accepted_modes}')
            except Exception as exc:
                if time.monotonic() - last_wait_log >= 2:
                    print(f'WAITING for SDK connection/control mode: {exc}', file=sys.stderr, flush=True)
                    last_wait_log = time.monotonic()
                time.sleep(.5)
        controller = Controller(app, args.speed, args.turn_rate)
        if robot_mode == 18:
            controller.stop(force=True)
        bridge_mode = 'teleop' if args.teleop else 'follow'
        initial_motion = initial_dashboard.get('motion', {})
        last_special_request = initial_motion.get('special_request_id', 0)
        if type(last_special_request) is not int:
            last_special_request = 0
        special_action = 'recovery_failed' if robot_mode == 21 else 'idle'
        special_action_error = ('Robot starts in SDK action mode 21; inspect the pose before recovery.'
                                if robot_mode == 21 else '')
        try:
            exchange(args.dashboard, '/api/motion', dict(action='heartbeat', state='READY',
                     command=list(ZERO), mode=bridge_mode, robot_mode=robot_mode,
                     selectable=args.selectable, special_action=special_action,
                     special_ack_id=last_special_request,
                     special_action_error=special_action_error))
            if not args.teleop and not args.selectable:
                exchange(args.dashboard, '/api/motion', dict(action='start'))
                print('REAL FOLLOW ENABLED. Dashboard Stop / Ctrl+C stops. Keep remote stop available.', flush=True)
            elif args.selectable:
                print('SELECTABLE BRIDGE READY, DISARMED. Choose Follow or Teleop on dashboard.', flush=True)
            else:
                print('TELEOP READY, DISARMED. Enable teleop on the dashboard; release keys to stop.', flush=True)
        except Exception as exc:
            print(f'WAITING for dashboard/tunnel: {exc}', file=sys.stderr, flush=True)
        last_log = 0
        last_stand_request = 0
        stand_in_progress = False
        stand_started_at = None
        stand_stable_since = None
        special_recovery_started = None
        special_recovery_stable_since = None
        while True:
            started = time.monotonic()
            try:
                data = exchange(args.dashboard, '/api/target' if args.selectable else
                                '/api/teleop' if args.teleop else '/api/target')
                if args.selectable or args.teleop:
                    if not dashboard_seen:
                        initial_motion = data.get('motion', data)
                        seen_id = initial_motion.get('special_request_id', 0)
                        if type(seen_id) is int:
                            last_special_request = max(last_special_request, seen_id)
                        dashboard_seen = True
                if not sdk_connected(check):
                    raise RuntimeError('SDK connection unavailable; waiting to reconnect')
                elapsed = time.monotonic() - started
                if args.selectable:
                    requested_mode = data.get('motion', {}).get('selected_mode', bridge_mode)
                    if requested_mode in ('follow', 'teleop') and requested_mode != bridge_mode:
                        if any(controller.last_command):
                            controller.stop(force=True)
                        bridge_mode = requested_mode
                        stand_in_progress = False
                        stand_started_at = stand_stable_since = None
                        print(f'CONTROL MODE SWITCHED TO {bridge_mode.upper()} · DISARMED', flush=True)
                if args.teleop or (args.selectable and bridge_mode == 'teleop'):
                    teleop_data = data.get('motion', data) if args.selectable else data
                    request_id = teleop_data.get('stand_request_id', 0)
                    if type(request_id) is int and request_id > last_stand_request:
                        last_stand_request = request_id
                        mode_now = sdk_mode(app)
                        if mode_now == 0:
                            stand_up = getattr(app, 'standUp', None)
                            if not callable(stand_up):
                                raise RuntimeError('SDK binding does not provide standUp(); cannot execute keyboard stand command.')
                            try:
                                result = stand_up()
                            except Exception as exc:
                                raise RuntimeError(f'SDK standUp call failed: {type(exc).__name__}: {exc}') from exc
                            if result != 0:
                                raise RuntimeError(f'SDK standUp rejected: {result!r}')
                            stand_in_progress = True
                            stand_started_at = time.monotonic()
                            stand_stable_since = None
                            print('STAND-UP requested from dashboard. Waiting for SDK mode 1.', flush=True)
                        elif mode_now == 1:
                            print('STAND-UP requested; robot already reports standing mode 1.', flush=True)
                        else:
                            raise RuntimeError(f'Stand-up rejected in robot mode {mode_now}; allowed only in 0 or 1.')
                    special_id = teleop_data.get('special_request_id', 0)
                    special_request = teleop_data.get('special_request')
                    if type(special_id) is int and special_id > last_special_request and special_request:
                        last_special_request = special_id
                        mode_now = sdk_mode(app)
                        try:
                            if special_request == 'backflip':
                                if mode_now != 1 or teleop_data.get('requested'):
                                    raise RuntimeError('Backflip requires standing mode 1 and disarmed Teleop.')
                                method = getattr(app, 'backflip', None)
                                if not callable(method):
                                    raise RuntimeError('SDK binding does not provide backflip().')
                                result = method()
                                if result != 0:
                                    raise RuntimeError(f'SDK backflip rejected: {result!r}')
                                special_action = 'backflip_waiting_recovery'
                                print('BACKFLIP accepted by SDK; motion locked until operator recovery.', flush=True)
                            elif special_request == 'jump':
                                if mode_now != 1 or teleop_data.get('requested'):
                                    raise RuntimeError('Jump requires standing mode 1 and disarmed Teleop.')
                                method = getattr(app, 'jump', None)
                                if not callable(method):
                                    raise RuntimeError('SDK binding does not provide jump().')
                                result = method()
                                if result != 0:
                                    raise RuntimeError(f'SDK jump rejected: {result!r}')
                                special_action = 'jump_waiting_recovery'
                                print('JUMP accepted by SDK; motion locked until operator recovery.', flush=True)
                            elif special_request == 'two_leg_stand':
                                if mode_now != 1 or teleop_data.get('requested'):
                                    raise RuntimeError('Two-leg stand requires standing mode 1 and disarmed Teleop.')
                                method = getattr(app, 'twoLegStand', None)
                                if not callable(method):
                                    raise RuntimeError('SDK binding does not provide twoLegStand().')
                                result = method(0.0, 0.0)
                                if result != 0:
                                    raise RuntimeError(f'SDK twoLegStand rejected: {result!r}')
                                special_action = 'two_leg_active'
                                print('TWO-LEG STAND accepted; press C / Cancel two-leg stand to exit.', flush=True)
                            elif special_request == 'cancel_two_leg':
                                if special_action != 'two_leg_active':
                                    raise RuntimeError('Two-leg stand is not active in this bridge.')
                                method = getattr(app, 'cancelTwoLegStand', None)
                                if not callable(method):
                                    raise RuntimeError('SDK binding does not provide cancelTwoLegStand().')
                                method()
                                special_action = ('idle' if sdk_mode(app) == 1 else
                                                  'two_leg_waiting_recovery')
                                print('TWO-LEG STAND cancel requested.', flush=True)
                            elif special_request == 'recover_stand':
                                if special_action not in ('backflip_waiting_recovery',
                                                          'two_leg_waiting_recovery', 'recovery_failed'):
                                    raise RuntimeError('No completed special motion is awaiting recovery.')
                                mode_now = sdk_mode(app)
                                if mode_now == 1:
                                    special_action = 'idle'
                                elif mode_now in (0, 21):
                                    method = getattr(app, 'standUp', None)
                                    if not callable(method):
                                        raise RuntimeError('SDK binding does not provide standUp().')
                                    result = method()
                                    if result != 0:
                                        raise RuntimeError(f'SDK recovery stand-up rejected: {result!r}')
                                    special_action = 'recovering'
                                    special_recovery_started = time.monotonic()
                                    special_recovery_stable_since = None
                                else:
                                    raise RuntimeError(f'Recovery stand-up refused in robot mode {mode_now}.')
                            else:
                                raise RuntimeError('Unknown special SDK motion request.')
                            special_action_error = ''
                        except Exception as action_exc:
                                special_action = 'recovery_failed' if special_request == 'recover_stand' else 'idle'
                            special_action_error = f'{type(action_exc).__name__}: {action_exc}'
                            print(f'SPECIAL MOTION REJECTED: {special_action_error}', file=sys.stderr, flush=True)
                    if special_action == 'recovering':
                        mode_now = sdk_mode(app)
                        if mode_now == 1:
                            if special_recovery_stable_since is None:
                                special_recovery_stable_since = time.monotonic()
                            elif time.monotonic() - special_recovery_stable_since >= 3:
                                special_action = 'idle'
                                special_recovery_started = special_recovery_stable_since = None
                                print('SPECIAL MOTION recovery complete; bridge remains disarmed.', flush=True)
                        else:
                            special_recovery_stable_since = None
                        if (special_recovery_started is not None and
                                time.monotonic() - special_recovery_started > 12):
                            special_action = 'recovery_failed'
                            special_action_error = f'SDK recovery did not settle at mode 1; current mode={mode_now}.'
                            special_recovery_started = special_recovery_stable_since = None
                if stand_in_progress:
                    controller.mode = sdk_mode(app)
                    controller.move_sent = False
                    command = ZERO
                    if controller.mode == 1:
                        if stand_stable_since is None:
                            stand_stable_since = time.monotonic()
                            print('SDK reports standing mode 1. Waiting 3 seconds for stance to settle.', flush=True)
                        elif time.monotonic() - stand_stable_since >= 3:
                            stand_in_progress, stand_started_at, stand_stable_since = False, None, None
                            print('STAND-UP settled at mode 1. Teleop remains disarmed.', flush=True)
                    elif controller.mode not in (0, 10, 21, 51):
                        raise RuntimeError(f'Unexpected robot mode during stand-up: {controller.mode!r}.')
                    else:
                        stand_stable_since = None
                    if stand_in_progress and stand_started_at is not None and time.monotonic() - stand_started_at > 12:
                        stand_in_progress, stand_started_at, stand_stable_since = False, None, None
                        raise RuntimeError(f'SDK standUp did not reach standing mode 1; current mode={controller.mode!r}.')
                elif special_action != 'idle':
                    controller.mode = sdk_mode(app)
                    controller.move_sent = False
                    command = ZERO
                elif args.selectable and bridge_mode == 'teleop':
                    command = controller.step(dict(data.get('motion', {})), elapsed, mode='teleop')
                else:
                    command = controller.step(data, elapsed, mode=bridge_mode)
                if time.monotonic() - last_log >= 1:
                    is_teleop = bridge_mode == 'teleop'
                    teleop_data = data.get('motion', data) if args.selectable else data
                    reason = ('TELEOP' if any(command) else 'TELEOP STOP') if is_teleop else decision_reason(data, elapsed)
                    age_text = (f"command_age={teleop_data.get('teleop_age_seconds')}s " if is_teleop else
                                f"frame_age={data.get('frame_age_seconds')}s ")
                    sdk_result = f'move{command} accepted by SDK' if controller.move_sent else 'no SDK move sent while idle'
                    print(f"{reason} | {age_text}| mode={controller.mode} | {sdk_result}", flush=True)
                    last_log = time.monotonic()
                exchange(args.dashboard, '/api/motion', dict(action='heartbeat',
                         state=('STANDING' if stand_in_progress else 'ACTIVE' if any(command) else 'READY'),
                         command=list(command), mode=bridge_mode, robot_mode=controller.mode,
                         selectable=args.selectable, special_action=special_action,
                         special_ack_id=last_special_request,
                         special_action_error=special_action_error))
                time.sleep(max(0, .1 - (time.monotonic() - started)))
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                # A lost dashboard/SDK heartbeat must never leave a velocity command latched.
                if controller is not None and any(controller.last_command):
                    try:
                        controller.stop()
                    except Exception as stop_exc:
                        print(f'STOP attempt after communication error failed: {stop_exc}', file=sys.stderr, flush=True)
                try:
                    exchange(args.dashboard, '/api/motion', dict(action='stop'))
                except Exception:
                    pass
                try:
                    robot_mode = sdk_mode(app)
                except Exception:
                    robot_mode = controller.mode if controller is not None else None
                try:
                    exchange(args.dashboard, '/api/motion', dict(action='heartbeat', state='WAITING',
                             command=list(ZERO), error=str(exc), mode=bridge_mode, robot_mode=robot_mode,
                             selectable=args.selectable, special_action=special_action,
                             special_ack_id=last_special_request,
                             special_action_error=special_action_error))
                except Exception:
                    pass
                if time.monotonic() - last_wait_log >= 2:
                    print(f'WAITING for dashboard/SDK/cmd_vel: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
                    last_wait_log = time.monotonic()
                time.sleep(.5)
    except KeyboardInterrupt:
        print('Stopping robot control bridge.', flush=True)
    except Exception as exc:
        failed = True
        print(f'ROBOT CONTROL STOPPED: {exc}', file=sys.stderr, flush=True)
    finally:
        # Repeat zero on shutdown/error. Stop failures are explicit, never reported as success.
        if controller is not None:
            for _ in range(3):
                try:
                    controller.stop()
                except Exception as exc:
                    failed = True
                    print(f'STOP COMMAND FAILED: {exc}. Use physical remote stop.', file=sys.stderr, flush=True)
                time.sleep(.05)
        try:
            exchange(args.dashboard, '/api/motion', dict(action='heartbeat',
                     state='FAULT' if failed else 'STOPPED', command=list(ZERO),
                     error='Bridge stopped; inspect robot terminal' if failed else '',
                     mode=bridge_mode, robot_mode=sdk_mode(app) if app is not None else None,
                     selectable=args.selectable, special_action=special_action,
                     special_ack_id=last_special_request,
                     special_action_error=special_action_error))
        except Exception:
            pass
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
