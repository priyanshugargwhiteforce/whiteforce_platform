"""
LIVE EMPLOYEE LOCATION (attendance app)
------------------------------------------
A manager opens an employee in the app -> the employee's phone starts
streaming GPS fixes -> the manager's map updates live. The full client
contract is in notifications/docs/ATTENDANCE_APP_INTEGRATION.md; this is the server side.

    manager  --track_start-->  server  --FCM data "location_request"-->  employee phone
                                       (+ socket "location_request" if it is online)
    employee --location_update-->  server  --employee_location-->  every watching manager
    manager  --track_stop / disconnect-->  server  (last watcher gone)
                                       --FCM + socket "location_stop"-->  employee phone

Why both channels: Socket.IO carries the coordinates (instant, cheap);
FCM only carries start/stop, because it is the one thing that can wake a
phone whose app is closed. Streaming coordinates over FCM would arrive
late and get throttled.

Who may do what comes from the per-user JWT (user_token.py), never from
the shared API key. Room names include company_id, so a manager can only
ever join rooms of their own company, and a phone only ever publishes to
its own room (derived from its token, not from anything it sends).

State that must survive several worker processes (who is watching whom,
last fix) lives in the DB (TrackingSession, EmployeeLastLocation), not in
memory. Room delivery across workers needs USE_REDIS_SOCKETIO=True.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone as dt_timezone

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone
from firebase_admin import messaging

from .fcm_service import get_firebase_app
from .models import EmployeeDevice, EmployeeLastLocation, TrackingSession
from .sio import sio

logger = logging.getLogger('notifications')

MIN_INTERVAL = getattr(settings, 'LOCATION_MIN_INTERVAL_SECONDS', 3)
OFFLINE_AFTER = getattr(settings, 'LOCATION_OFFLINE_AFTER_SECONDS', 60)
SESSION_MAX_MINUTES = getattr(settings, 'LOCATION_SESSION_MAX_MINUTES', 30)
WATCHDOG_EVERY_SECONDS = 15

# Phone-side statuses an employee app may report (relayed to managers).
EMPLOYEE_STATUSES = ('permission_denied', 'gps_off', 'stopped', 'battery_saver')

FCM_DOMAIN = 'attendance'


# ── Rooms ────────────────────────────────────────────────────────────────
def _safe(value: str) -> str:
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in str(value).strip())[:40]


def employee_room(company_id: str, employee_id: str) -> str:
    """The employee's own phone(s): start/stop commands go here."""
    return f"att_emp_{_safe(company_id)}_{_safe(employee_id)}"


def watchers_room(company_id: str, employee_id: str) -> str:
    """Every manager currently watching this employee: fixes go here."""
    return f"att_loc_{_safe(company_id)}_{_safe(employee_id)}"


# ── Payload validation ───────────────────────────────────────────────────
def _optional_float(data, key, low=None, high=None):
    value = data.get(key)
    if value in (None, ''):
        return None
    value = float(value)
    if (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{key} out of range")
    return value


def _parse_ts(raw):
    """Phone timestamp: epoch ms, epoch seconds or ISO-8601. Missing -> now.
    Future values are clamped to now (bad phone clocks)."""
    now = timezone.now()
    if raw in (None, ''):
        return now
    if isinstance(raw, (int, float)):
        seconds = raw / 1000 if raw > 1e12 else raw
        ts = datetime.fromtimestamp(seconds, tz=dt_timezone.utc)
    else:
        ts = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        if timezone.is_naive(ts):
            ts = timezone.make_aware(ts, dt_timezone.utc)
    return min(ts, now)


def parse_location(data) -> dict:
    """Raises ValueError with a client-readable message on bad input."""
    if not isinstance(data, dict):
        raise ValueError("payload must be an object")
    try:
        lat = float(data['lat'])
        lng = float(data['lng'])
    except (KeyError, TypeError, ValueError):
        raise ValueError("lat and lng are required numbers")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError("lat/lng out of range")
    try:
        battery = _optional_float(data, 'battery', 0, 100)
        return {
            'latitude': lat,
            'longitude': lng,
            'accuracy': _optional_float(data, 'accuracy', 0),
            'speed': _optional_float(data, 'speed', 0),
            'heading': _optional_float(data, 'heading', 0, 360),
            'battery': int(battery) if battery is not None else None,
            'recorded_at': _parse_ts(data.get('ts')),
        }
    except (TypeError, ValueError) as exc:
        raise ValueError(f"bad field: {exc}")


# ── DB work (sync; called through sync_to_async from socket handlers) ────
def _active(company_id, employee_id):
    return TrackingSession.objects.filter(
        company_id=company_id, employee_id=employee_id, ended_at__isnull=True,
    )


def record_location(identity, data) -> dict:
    """
    Stores one fix from `identity`'s own phone. Shared by the socket event
    and the REST fallback. Returns:
        accepted      stored + should be relayed to managers
        reason        why not, when not accepted
        payload       what managers receive (when accepted)
        watchers      active sessions for this employee (0 -> phone may stop)
        now_sharing   True when this fix moved sessions to 'sharing'
    """
    company_id, employee_id = identity.company_id, identity.user_id
    fix = parse_location(data)  # ValueError -> caller reports it

    watchers = _active(company_id, employee_id).count()
    result = {'accepted': False, 'reason': '', 'payload': None,
              'watchers': watchers, 'now_sharing': False}

    if watchers == 0:
        result['reason'] = 'nobody_watching'
        return result

    # cache.add only succeeds once per window -> at most one fix per
    # MIN_INTERVAL seconds per employee, however fast the phone sends.
    if not cache.add(f"loc_rl:{company_id}:{employee_id}", 1, timeout=MIN_INTERVAL):
        result['reason'] = 'too_frequent'
        return result

    last = EmployeeLastLocation.objects.filter(company_id=company_id, employee_id=employee_id).first()
    if last and fix['recorded_at'] < last.recorded_at:
        result['reason'] = 'out_of_order'  # a delayed retry of an older fix
        return result

    last, _ = EmployeeLastLocation.objects.update_or_create(
        company_id=company_id, employee_id=employee_id, defaults=fix,
    )
    payload = last.as_payload()
    payload['name'] = identity.name
    result.update(accepted=True, payload=payload)

    moved = _active(company_id, employee_id).filter(
        status__in=['requested', 'offline'],
    ).update(status='sharing')
    result['now_sharing'] = moved > 0
    return result


def _start_session(identity, sid, employee_id):
    company_id = identity.company_id
    # Same socket asking again (screen re-opened) replaces its old session.
    _active(company_id, employee_id).filter(manager_sid=sid).update(
        ended_at=timezone.now(), end_reason='restarted',
    )
    already_sharing = _active(company_id, employee_id).filter(status='sharing').exists()
    session = TrackingSession.objects.create(
        company_id=company_id, employee_id=employee_id,
        manager_id=identity.user_id, manager_sid=sid,
        status='sharing' if already_sharing else 'requested',
    )
    last = EmployeeLastLocation.objects.filter(company_id=company_id, employee_id=employee_id).first()
    return session, (last.as_payload() if last else None)


def _end_sessions(sid, reason, employee_id=None) -> list:
    """Ends this socket's sessions (all of them, or one employee's).
    Returns [(company_id, employee_id)] that now have nobody watching."""
    qs = TrackingSession.objects.filter(manager_sid=sid, ended_at__isnull=True)
    if employee_id is not None:
        qs = qs.filter(employee_id=employee_id)
    pairs = set(qs.values_list('company_id', 'employee_id'))
    qs.update(ended_at=timezone.now(), end_reason=reason)
    return [p for p in pairs if not _active(*p).exists()]


def _pending_request_for(identity) -> bool:
    return _active(identity.company_id, identity.user_id).exists()


def _watchdog_tick() -> dict:
    """Expires over-long sessions and flags employees whose phone went
    quiet. The conditional updates make it safe to run in every worker."""
    now = timezone.now()
    events = {'expired': [], 'offline': [], 'stop': []}

    expired = TrackingSession.objects.filter(
        ended_at__isnull=True, started_at__lt=now - timedelta(minutes=SESSION_MAX_MINUTES),
    )
    for s in list(expired):
        if TrackingSession.objects.filter(id=s.id, ended_at__isnull=True).update(
                ended_at=now, end_reason='expired'):
            events['expired'].append((s.manager_sid, s.employee_id))
            if not _active(s.company_id, s.employee_id).exists():
                events['stop'].append((s.company_id, s.employee_id))

    cutoff = now - timedelta(seconds=OFFLINE_AFTER)
    candidates = set(TrackingSession.objects.filter(
        ended_at__isnull=True, status__in=['requested', 'sharing'], started_at__lt=cutoff,
    ).values_list('company_id', 'employee_id'))
    for company_id, employee_id in candidates:
        last = EmployeeLastLocation.objects.filter(company_id=company_id, employee_id=employee_id).first()
        if last and last.updated_at >= cutoff:
            continue
        moved = _active(company_id, employee_id).filter(
            status__in=['requested', 'sharing'], started_at__lt=cutoff,
        ).update(status='offline')
        if moved:
            events['offline'].append((company_id, employee_id,
                                      last.updated_at.isoformat() if last else None))
    return events


# ── FCM start/stop (data-only, high priority -> wakes a closed app) ──────
def send_location_command(company_id, employee_id, command, extra=None) -> dict:
    close_old_connections()  # runs in a worker thread, not a request
    tokens = list(EmployeeDevice.objects.filter(
        company_id=company_id, employee_id=employee_id,
    ).values_list('fcm_token', flat=True))
    if not tokens:
        logger.info("Location %s | no registered device | %s/%s", command, company_id, employee_id)
        return {'tokens': 0, 'sent': 0}

    data = {'type': command, 'company_id': str(company_id), 'employee_id': str(employee_id)}
    data.update({str(k): str(v) for k, v in (extra or {}).items()})
    # A stale "start" is useless once the manager has left; a "stop" should
    # still land if the phone was briefly offline.
    ttl = timedelta(seconds=60 if command == 'location_request' else 600)

    try:
        app = get_firebase_app(FCM_DOMAIN)
        response = messaging.send_each_for_multicast(
            messaging.MulticastMessage(
                tokens=tokens, data=data,
                android=messaging.AndroidConfig(priority='high', ttl=ttl),
            ),
            app=app,
        )
    except Exception as exc:
        logger.error("Location %s | FCM failed | %s/%s | %s", command, company_id, employee_id, exc)
        return {'tokens': len(tokens), 'sent': 0, 'error': str(exc)}

    # Only "unregistered" means the token itself is dead. A sender-id
    # mismatch means the server is using a different Firebase project's key
    # than the app was built with -- a config problem, so keep the token.
    dead = [
        t for t, r in zip(tokens, response.responses)
        if not r.success and isinstance(r.exception, messaging.UnregisteredError)
    ]
    if any(not r.success and isinstance(r.exception, messaging.SenderIdMismatchError)
           for r in response.responses):
        logger.error("Location %s | FCM SenderIdMismatch: the server's Firebase key is not "
                     "from the attendance app's Firebase project", command)
    if dead:
        EmployeeDevice.objects.filter(fcm_token__in=dead).delete()
    logger.info("Location %s | FCM | %s/%s | sent=%d failed=%d pruned=%d",
                command, company_id, employee_id,
                response.success_count, response.failure_count, len(dead))
    return {'tokens': len(tokens), 'sent': response.success_count}


async def _send_command(company_id, employee_id, command, extra=None):
    payload = {'company_id': company_id, 'employee_id': employee_id, **(extra or {})}
    await sio.emit(command, payload, room=employee_room(company_id, employee_id))
    # thread_sensitive=False: an FCM round-trip must not block the shared
    # thread every other sync_to_async DB call waits on.
    await sync_to_async(send_location_command, thread_sensitive=False)(
        company_id, employee_id, command, extra,
    )


async def _stop_employee(company_id, employee_id, reason):
    await _send_command(company_id, employee_id, 'location_stop', {'reason': reason})


def _status(employee_id, status, **extra):
    return {'employee_id': employee_id, 'status': status, **extra}


# ── Watchdog ─────────────────────────────────────────────────────────────
_watchdog_started = False


async def _watchdog_loop():
    while True:
        await sio.sleep(WATCHDOG_EVERY_SECONDS)
        try:
            events = await sync_to_async(_watchdog_tick)()
            for manager_sid, employee_id in events['expired']:
                await sio.emit('employee_location_status',
                               _status(employee_id, 'expired'), to=manager_sid)
            for company_id, employee_id, last_seen in events['offline']:
                await sio.emit('employee_location_status',
                               _status(employee_id, 'offline', last_seen=last_seen),
                               room=watchers_room(company_id, employee_id))
            for company_id, employee_id in events['stop']:
                await _stop_employee(company_id, employee_id, 'expired')
        except Exception:
            logger.exception("Location watchdog tick failed")


def _ensure_watchdog():
    global _watchdog_started
    if not _watchdog_started:
        _watchdog_started = True
        sio.start_background_task(_watchdog_loop)


# ── Hooks called from sio.py ─────────────────────────────────────────────
async def on_identity_connected(sid, identity):
    """Every token-authenticated socket joins its own employee room, so it
    can receive start/stop. If a manager is already waiting (e.g. the
    phone reconnected), ask for location straight away."""
    _ensure_watchdog()
    await sio.enter_room(sid, employee_room(identity.company_id, identity.user_id))
    if await sync_to_async(_pending_request_for)(identity):
        await sio.emit('location_request',
                       {'company_id': identity.company_id, 'employee_id': identity.user_id},
                       to=sid)


async def on_disconnect(sid):
    """A manager closing the app ends their sessions, same as track_stop."""
    for company_id, employee_id in await sync_to_async(_end_sessions)(sid, 'disconnected'):
        await _stop_employee(company_id, employee_id, 'no_watchers')


async def _identity(sid):
    try:
        return (await sio.get_session(sid)).get('identity')
    except KeyError:
        return None


# ── Socket events ────────────────────────────────────────────────────────
# Each handler's return value is sent back as the Socket.IO acknowledgement,
# so clients can use emitWithAck / an ack callback to see errors.

@sio.on('track_start')
async def track_start(sid, data):
    identity = await _identity(sid)
    employee_id = str((data or {}).get('employee_id') or '').strip()
    if not identity:
        return {'ok': False, 'error': 'login_token_required'}
    if not employee_id:
        return {'ok': False, 'error': 'employee_id_required'}
    if not identity.can_track(employee_id):
        logger.warning("track_start denied | %s -> %s", identity, employee_id)
        return {'ok': False, 'error': 'not_allowed'}

    session, last = await sync_to_async(_start_session)(identity, sid, employee_id)
    await sio.enter_room(sid, watchers_room(identity.company_id, employee_id))
    if last:
        await sio.emit('employee_location', {**last, 'is_last_known': True}, to=sid)
    await sio.emit('employee_location_status', _status(employee_id, session.status), to=sid)

    if session.status == 'requested':
        await _send_command(identity.company_id, employee_id, 'location_request',
                            {'session_id': session.id})
    logger.info("track_start | %s -> %s | session=%s | status=%s",
                identity, employee_id, session.id, session.status)
    return {'ok': True, 'session_id': session.id, 'status': session.status,
            'last_location': last}


@sio.on('track_stop')
async def track_stop(sid, data):
    identity = await _identity(sid)
    employee_id = str((data or {}).get('employee_id') or '').strip()
    if not identity or not employee_id:
        return {'ok': False, 'error': 'employee_id_required'}

    no_watchers = await sync_to_async(_end_sessions)(sid, 'manager_stopped', employee_id)
    await sio.leave_room(sid, watchers_room(identity.company_id, employee_id))
    for company_id, emp_id in no_watchers:
        await _stop_employee(company_id, emp_id, 'no_watchers')
    return {'ok': True}


@sio.on('location_update')
async def location_update(sid, data):
    identity = await _identity(sid)
    if not identity:
        return {'ok': False, 'error': 'login_token_required'}
    try:
        result = await sync_to_async(record_location)(identity, data)
    except ValueError as exc:
        return {'ok': False, 'error': str(exc)}
    await relay_location_result(identity, result)
    if result['watchers'] == 0:
        await sio.emit('location_stop', {'reason': 'no_watchers'}, to=sid)
    return {'ok': True, 'accepted': result['accepted'], 'reason': result['reason'],
            'keep_sharing': result['watchers'] > 0}


@sio.on('location_status')
async def location_status(sid, data):
    """Phone tells managers why it can't share (permission denied, GPS off...)."""
    identity = await _identity(sid)
    status = str((data or {}).get('status') or '')
    if not identity:
        return {'ok': False, 'error': 'login_token_required'}
    if status not in EMPLOYEE_STATUSES:
        return {'ok': False, 'error': f"status must be one of {EMPLOYEE_STATUSES}"}
    await sio.emit('employee_location_status', _status(identity.user_id, status),
                   room=watchers_room(identity.company_id, identity.user_id))
    return {'ok': True}


async def relay_location_result(identity, result):
    """Pushes an accepted fix (and a 'sharing' transition) to the managers."""
    if not result['accepted']:
        return
    room = watchers_room(identity.company_id, identity.user_id)
    await sio.emit('employee_location', result['payload'], room=room)
    if result['now_sharing']:
        await sio.emit('employee_location_status', _status(identity.user_id, 'sharing'), room=room)
