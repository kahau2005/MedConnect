import hashlib
import hmac
import json
import logging

import firebase_admin
import requests
from django.conf import settings
from django.utils import timezone
from firebase_admin import credentials, messaging
from getstream.models import ChannelInput, ChannelMemberRequest, UserRequest
from getstream.stream import Stream

logger = logging.getLogger(__name__)

_chat_client: Stream | None = None


def create_order(
    order_id,
    amount,
    description=None,
    callback_url=None,
):
    app_id = settings.ZALOPAY_APP_ID
    key1 = settings.ZALOPAY_KEY1
    endpoint = f"{settings.ZALOPAY_ENDPOINT.rstrip('/')}/create"
    resolved_callback_url = callback_url or settings.ZALOPAY_CALLBACK_URL

    now = timezone.now()
    trans_id = f"{now.strftime('%y%m%d_%H%M%S')}_{order_id}"
    app_time = int(now.timestamp() * 1000)
    amount_int = int(amount)

    embed_data = json.dumps({})
    item = json.dumps([])

    params = {
        "app_id": app_id,
        "app_trans_id": trans_id,
        "app_user": "demo_user",
        "app_time": app_time,
        "amount": amount_int,
        "description": description,
        "item": item,
        "embed_data": embed_data,
        "bank_code": "",
        "callback_url": resolved_callback_url,
    }

    data_str = (
        f"{app_id}|{trans_id}|{params['app_user']}|{amount_int}"
        f"|{app_time}|{embed_data}|{item}"
    )

    mac = hmac.new(
        key1.encode("utf-8"), data_str.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    params["mac"] = mac

    response = requests.post(endpoint, data=params, timeout=10)
    response.raise_for_status()
    result = response.json()

    result["app_trans_id"] = trans_id
    return result


def verify_callback(data):
    mac = data.get("mac")
    data_str = data.get("data")

    if not mac or not data_str or not isinstance(data_str, str):
        return False, "Thiếu mac hoặc data trong request"

    key2 = settings.ZALOPAY_KEY2
    if not key2:
        logger.error("ZALOPAY_KEY2 is not configured")
        return False, "Thiếu cấu hình xác thực thanh toán"

    mac_key2 = hmac.new(
        key2.encode("utf-8"), data_str.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(str(mac), mac_key2):
        return False, "Mac nhận được không đúng"

    try:
        parsed = json.loads(data_str)
    except json.JSONDecodeError:
        return False, "Dữ liệu callback không phải JSON hợp lệ"

    if not isinstance(parsed, dict):
        return False, "Dữ liệu callback không hợp lệ"

    return True, parsed


def _ensure_firebase_app():
    if not firebase_admin._apps:
        cred = credentials.Certificate(settings.FIREBASE_CREDENTIALS_PATH)
        firebase_admin.initialize_app(cred)


def send_push_notification(tokens, title, body, data=None):
    if not tokens:
        return None

    if isinstance(tokens, str):
        tokens = [tokens]

    _ensure_firebase_app()

    android_conf = messaging.AndroidConfig(
        priority="high",
    )

    message = messaging.MulticastMessage(
        notification=messaging.Notification(
            title=title,
            body=body,
        ),
        data=data or {},
        tokens=tokens,
        android=android_conf,
    )
    return messaging.send_each_for_multicast(message)


def extract_invalid_fcm_tokens(tokens, batch_response):
    if not tokens or not batch_response:
        return []
    invalid_tokens = []
    for token, resp in zip(tokens, batch_response.responses, strict=False):
        if not resp.success and isinstance(
            resp.exception, messaging.UnregisteredError
        ):
            invalid_tokens.append(token)
    return invalid_tokens


def get_chat_client() -> Stream:
    global _chat_client
    if _chat_client is None:
        _chat_client = Stream(
            api_key=settings.STREAM_API_KEY,
            api_secret=settings.STREAM_API_SECRET,
        )
    return _chat_client


def get_or_create_chatroom(appointment):
    client = get_chat_client()
    channel_id = f"appointment_{appointment.id + 700}"
    doctor_id = str(appointment.doctor_id)
    patient_id = str(appointment.user_id)
    doctor_fullname = (
        f"{appointment.doctor.user.first_name} {appointment.doctor.user.last_name}"
    )
    patient_fullname = f"{appointment.user.first_name} {appointment.user.last_name}"
    client.upsert_users(
        UserRequest(id=doctor_id, name=doctor_fullname, role="user"),
        UserRequest(id=patient_id, name=patient_fullname, role="user"),
    )
    channel = client.chat.channel("messaging", channel_id)
    channel.get_or_create(
        data=ChannelInput(
            created_by_id=doctor_id,
            members=[
                ChannelMemberRequest(user_id=doctor_id),
                ChannelMemberRequest(user_id=patient_id),
            ],
            custom={
                "name": f"Appointment {channel_id}",
                "appointment_id": appointment.id,
            },
        )
    )
    return channel_id
