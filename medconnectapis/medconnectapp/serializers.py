import logging
import re
from datetime import timedelta

import nh3
import requests
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from PIL import Image
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.serializers import ModelSerializer

from medconnectapp import utils

from .models import (
    Appointment,
    AppointmentService,
    Disease,
    Doctor,
    FCMDevice,
    Medicine,
    MedicineCategory,
    PatientProfile,
    Payment,
    Prescription,
    PrescriptionDetail,
    Review,
    Service,
    Specialty,
    TestResult,
    User,
)

logger = logging.getLogger(__name__)


class PaymentGatewayError(APIException):
    status_code = 502
    default_detail = {"err": "Lỗi kết nối cổng thanh toán ZaloPay"}
    default_code = "payment_gateway_error"


class PrescriptionDetailSerializer(ModelSerializer):
    quantity = serializers.IntegerField(min_value=1)
    dose = serializers.IntegerField(min_value=1)
    frequency = serializers.IntegerField(min_value=1)
    duration_day = serializers.IntegerField(min_value=1)

    class Meta:
        model = PrescriptionDetail
        fields = "__all__"
        extra_kwargs = {
            "id": {"read_only": True},
            "prescription": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
            "unit_price": {"read_only": True},
            "active": {"read_only": True},
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["medicine"] = {"id": instance.medicine_id, "name": instance.medicine.name}
        return data

    @transaction.atomic
    def create(self, validated_data):
        prescription = self.context.get("prescription")
        if prescription.appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )

        medicine = validated_data["medicine"]
        quantity = validated_data["quantity"]
        today = timezone.localdate()

        updated = Medicine.objects.filter(
            pk=medicine.pk,
            active=True,
            expired__gte=today,
            stock__gte=quantity,
        ).update(
            stock=F("stock") - quantity,
            updated_at=timezone.now(),
        )

        if updated == 0:
            current_med = Medicine.objects.filter(pk=medicine.pk, active=True).first()
            if not current_med:
                raise serializers.ValidationError({"err": "Không tìm thấy thuốc"})
            if current_med.expired < today:
                raise serializers.ValidationError({"err": "Thuốc đã hết hạn sử dụng"})
            raise serializers.ValidationError({"err": "Không đủ số lượng tồn kho"})

        return PrescriptionDetail.objects.create(
            prescription=prescription,
            medicine=medicine,
            unit_price=medicine.unit_price,
            quantity=quantity,
            dose=validated_data["dose"],
            frequency=validated_data["frequency"],
            duration_day=validated_data["duration_day"],
            instruction=validated_data.get("instruction"),
        )

    @transaction.atomic
    def delete(self, instance):
        appointment = instance.prescription.appointment
        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )

        updated = PrescriptionDetail.objects.filter(
            pk=instance.pk,
            active=True,
        ).update(active=False, updated_at=timezone.now())

        if updated == 0:
            return

        Medicine.objects.filter(pk=instance.medicine_id).update(
            stock=F("stock") + instance.quantity,
            updated_at=timezone.now(),
        )
        instance.active = False


class PrescriptionSerializer(ModelSerializer):
    details = PrescriptionDetailSerializer(many=True, read_only=True)

    class Meta:
        model = Prescription
        fields = "__all__"
        extra_kwargs = {
            "id": {"read_only": True},
            "appointment": {"read_only": True},
            "active": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
            "status": {"read_only": True},
        }


class SimplePrescriptionSerializer(ModelSerializer):
    class Meta:
        model = Prescription
        fields = "__all__"
        extra_kwargs = {
            "id": {"read_only": True},
            "appointment": {"read_only": True},
            "active": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
        }

    def validate(self, attrs):
        appointment = self.context.get("appointment")
        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError({"err": "Trạng thái không hợp lệ"})
        return attrs


class DoctorSerializer(ModelSerializer):
    avg_rating = serializers.FloatField(read_only=True)
    appointment_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Doctor
        fields = [
            "user_id",
            "background",
            "specialty_id",
            "avg_rating",
            "appointment_count",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = instance.user
        data["id"] = instance.user_id
        data["first_name"] = user.first_name
        data["last_name"] = user.last_name
        data["email"] = user.email
        data["avatar"] = user.avatar.url
        return data


class AppointmentSerializer(ModelSerializer):
    doctor_info = DoctorSerializer(source="doctor", read_only=True)

    class Meta:
        extra_kwargs = {
            "id": {"read_only": True},
            "user": {"read_only": True},
            "status": {"read_only": True},
            "active": {"read_only": True},
            "symptoms": {"read_only": True},
            "diagnosis": {"read_only": True},
            "doctor": {"write_only": True},
        }
        model = Appointment
        fields = [
            "id",
            "user",
            "doctor",
            "doctor_info",
            "status",
            "start",
            "reason",
            "symptoms",
            "diagnosis",
        ]

    def validate(self, attrs):
        request = self.context.get("request")
        user = request.user if request and request.user else None
        if user and user.role == User.UserRole.PATIENT:
            if not hasattr(user, "patient_profile"):
                raise serializers.ValidationError({"err": "Thiếu hồ sơ bệnh nhân"})

        doctor = attrs.get("doctor")
        start = attrs.get("start")

        if doctor and user and doctor.user_id == user.id:
            raise serializers.ValidationError(
                {"err": "Bác sĩ không thể tự đặt lịch khám với chính mình"}
            )

        if start:
            now = timezone.now()
            if start <= now:
                raise serializers.ValidationError(
                    {"err": "Đặt lịch khám trong quá khứ"}
                )

        if doctor and start:
            candidate_schedules = doctor.doctorschedule_set.filter(
                active=True,
                start_time__lte=start,
                start_time__gte=start - timedelta(hours=24),
            )
            matching_schedule = None
            for schedule in candidate_schedules:
                shift_end = schedule.start_time + timedelta(hours=schedule.hours)
                slot_end = start + timedelta(minutes=schedule.duration)
                if schedule.start_time <= start and slot_end <= shift_end:
                    matching_schedule = schedule
                    break

            if not matching_schedule:
                raise serializers.ValidationError(
                    {"err": "Bác sĩ không làm việc vào khung giờ này"}
                )
            attrs["_schedule_duration"] = matching_schedule.duration

        input_fields = ["reason", "symptoms"]
        for field in input_fields:
            if field in attrs and isinstance(attrs.get(field), str):
                if nh3.is_html(attrs.get(field)):
                    raise serializers.ValidationError({"err": "Dữ liệu không hợp lệ"})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        start = validated_data["start"]
        duration = validated_data.pop("_schedule_duration", 15)
        doctor = Doctor.objects.select_for_update().get(
            pk=validated_data["doctor"].pk
        )
        active_statuses = [
            Appointment.AppointmentStatus.SCHEDULED,
            Appointment.AppointmentStatus.PENDING,
        ]
        window_start = start - timedelta(minutes=duration)
        window_end = start + timedelta(minutes=duration)

        overlapped_doctor = Appointment.objects.filter(
            active=True,
            doctor=doctor,
            status__in=active_statuses,
            start__lt=window_end,
            start__gt=window_start,
        )
        if overlapped_doctor.exists():
            raise serializers.ValidationError(
                {"err": "Thời gian đặt trùng với lịch khám khác"}
            )

        user = validated_data.get("user")
        if user is not None:
            overlapped_patient = Appointment.objects.filter(
                active=True,
                user=user,
                status__in=active_statuses,
                start__lt=window_end,
                start__gt=window_start,
            )
            if overlapped_patient.exists():
                raise serializers.ValidationError(
                    {"err": "Bạn đã có lịch khám khác trong khung giờ này"}
                )

        return super().create(validated_data)


class AppointmentUpdateSerializer(AppointmentSerializer):
    class Meta(AppointmentSerializer.Meta):
        extra_kwargs = {
            "id": {"read_only": True},
            "user": {"read_only": True},
            "doctor": {"read_only": True},
            "start": {"read_only": True},
            "active": {"read_only": True},
            "reason": {"read_only": True},
            "status": {"read_only": False},
            "symptoms": {"read_only": False},
            "diagnosis": {"read_only": False},
        }

    def validate(self, attrs):
        request = self.context.get("request")
        if request and request.user:
            user = request.user

            if user.role == User.UserRole.PATIENT:
                if "symptoms" in attrs or "diagnosis" in attrs:
                    raise serializers.ValidationError(
                        {"err": "Bệnh nhân không có quyền cập nhật"}
                    )

        return super().validate(attrs)

    def validate_status(self, value):
        if not self.instance:
            return value

        user = self.context.get("request").user
        current_status = self.instance.status

        if value == Appointment.AppointmentStatus.COMPLETED:
            raise serializers.ValidationError(
                {"err": "Không được tự ý hoàn thành lịch khám"}
            )

        if user.role == User.UserRole.PATIENT:
            if value != Appointment.AppointmentStatus.CANCELED:
                raise serializers.ValidationError(
                    {"err": "Bệnh nhân chỉ có quyền hủy lịch khám"}
                )
            if current_status != Appointment.AppointmentStatus.SCHEDULED:
                raise serializers.ValidationError(
                    {"err": "Chỉ có thể hủy lịch khám ở trạng thái đã đặt"}
                )

        elif user.role == User.UserRole.DOCTOR:
            if value == current_status:
                return value
            if current_status != Appointment.AppointmentStatus.SCHEDULED or value not in (
                Appointment.AppointmentStatus.PENDING,
                Appointment.AppointmentStatus.CANCELED,
            ):
                raise serializers.ValidationError(
                    {"err": "Trạng thái lịch khám không hợp lệ"}
                )

        return value


class ReviewSerializer(ModelSerializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)

    class Meta:
        model = Review
        fields = "__all__"
        extra_kwargs = {
            "appointment": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
        }

    def validate(self, attrs):
        appointment = self.context.get("appointment")
        if not appointment:
            raise serializers.ValidationError({"err": "Thiếu thông tin lịch khám"})

        if appointment.status != Appointment.AppointmentStatus.COMPLETED:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )

        if Review.objects.filter(appointment=appointment).exists():
            raise serializers.ValidationError(
                {"err": "Lịch khám này đã được đánh giá"}
            )
        return super().validate(attrs)

    def validate_comment(self, value):
        if value:
            if nh3.is_html(value):
                raise serializers.ValidationError({"err": "Comment không hợp lệ"})
        return value


class TestResultSerializer(ModelSerializer):
    class Meta:
        model = TestResult
        fields = "__all__"
        extra_kwargs = {
            "id": {"read_only": True},
            "appointment_service": {"read_only": True},
            "tested_by": {"read_only": True},
            "active": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
        }

    def validate(self, attrs):
        if "conclusion" in attrs and isinstance(attrs.get("conclusion"), str):
            if nh3.is_html(attrs.get("conclusion")):
                raise serializers.ValidationError({"err": "Dữ liệu không hợp lệ"})
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        appointment_service = self.context.get("appointment_service")
        appointment = appointment_service.appointment
        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )
        if TestResult.objects.filter(appointment_service=appointment_service).exists():
            raise serializers.ValidationError(
                {"err": "Dịch vụ này đã có kết quả xét nghiệm"}
            )
        validated_data["tested_by"] = request.user.doctor_profile
        return super().create(
            {**validated_data, "appointment_service": appointment_service}
        )


class AppointmentServiceSerializer(ModelSerializer):
    test_result = TestResultSerializer(read_only=True)
    quantity = serializers.IntegerField(min_value=1)

    class Meta:
        model = AppointmentService
        fields = "__all__"
        extra_kwargs = {
            "id": {"read_only": True},
            "appointment": {"read_only": True},
            "created_at": {"read_only": True},
            "updated_at": {"read_only": True},
            "unit_price": {"read_only": True},
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["service"] = {
            "id": instance.service_id,
            "name": instance.service.name,
        }
        return data

    def create(self, validated_data):
        appointment = self.context.get("appointment")
        service = validated_data.get("service")
        quantity = validated_data.get("quantity")

        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )
        return AppointmentService.objects.create(
            appointment=appointment,
            service=service,
            quantity=quantity,
            unit_price=service.price,
        )

    def update(self, instance, validated_data):
        appointment = instance.appointment
        service = validated_data.get("service", instance.service)
        quantity = validated_data.get("quantity", instance.quantity)
        active = validated_data.get("active", instance.active)

        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )

        instance.service = service
        instance.quantity = quantity
        instance.unit_price = service.price
        instance.active = active
        instance.save()
        return instance


class DiseaseSerializer(ModelSerializer):
    class Meta:
        model = Disease
        fields = "__all__"


class DetailAppointmentSerializer(ModelSerializer):
    prescriptions = PrescriptionSerializer(
        many=True, read_only=True, source="prescription_set"
    )
    services = AppointmentServiceSerializer(many=True, read_only=True)
    diagnosis = DiseaseSerializer(many=False, read_only=True)

    class Meta:
        model = Appointment
        fields = "__all__"
        extra_kwargs = {"user": {"read_only": True}}


class DetailServiceSerializer(ModelSerializer):
    class Meta:
        model = Service
        fields = "__all__"


class SpecialtySerializer(ModelSerializer):
    class Meta:
        model = Specialty
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.image:
            data["image"] = instance.image.url
        return data


class PatientProfileSerializer(ModelSerializer):
    class Meta:
        model = PatientProfile
        fields = "__all__"
        extra_kwargs = {
            "user": {"read_only": True},
        }

    def validate_dob(self, value):
        if value >= timezone.localdate():
            raise serializers.ValidationError({"err": "Ngày sinh phải trong quá khứ."})
        return value

    def validate(self, attrs):
        input_fields = ["allergies", "chronic_diseases", "address"]
        for field in input_fields:
            if field in attrs and isinstance(attrs.get(field), str):
                if nh3.is_html(attrs.get(field)):
                    raise serializers.ValidationError({"err": "Dữ liệu không hợp lệ"})
        return attrs


class SimpleUserSerializer(ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "first_name", "last_name", "email", "phone", "avatar", "role"]
        extra_kwargs = {
            "role": {"read_only": True},
        }

    def validate_phone(self, value):
        if not re.match(r"^\d{10}$", value):
            raise serializers.ValidationError({"err": "Số điện thoại không hợp lệ"})
        return value

    def validate_avatar(self, value):
        if value:
            if not value.content_type.startswith("image/"):
                raise serializers.ValidationError(
                    {"err": "Định dạng file avatar không hợp lệ"}
                )
            if value.size > 10 * 1024 * 1024:
                raise serializers.ValidationError({"err": "Ảnh có kích thước quá lớn"})
            try:
                img = Image.open(value)
                img.verify()
                value.seek(0)
            except Exception:
                raise serializers.ValidationError(
                    {"err": "File tải lên không phải là ảnh"}
                )
        return value

    def validate(self, attrs):
        input_fields = ["first_name", "last_name"]
        for field in input_fields:
            if field in attrs and isinstance(attrs[field], str):
                if nh3.is_html(attrs[field]):
                    raise serializers.ValidationError({"err": "Dữ liệu không hợp lệ"})
        return attrs


class UserSerializer(SimpleUserSerializer):
    class Meta:
        model = SimpleUserSerializer.Meta.model
        fields = SimpleUserSerializer.Meta.fields + ["username", "password"]
        extra_kwargs = {
            "role": {"read_only": True},
            "password": {"write_only": True, "required": True},
            "username": {"required": True, "allow_blank": False},
            "first_name": {"required": True, "allow_blank": False},
            "last_name": {"required": True, "allow_blank": False},
            "email": {"required": True, "allow_blank": False},
        }

    def validate(self, attrs):
        attrs = super().validate(attrs)

        if "username" in attrs and isinstance(attrs.get("username"), str):
            if nh3.is_html(attrs.get("username")):
                raise serializers.ValidationError({"err": "Dữ liệu không hợp lệ"})
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.avatar:
            data["avatar"] = (
                instance.avatar.url
                if hasattr(instance.avatar, "url")
                else str(instance.avatar)
            )
        return data

    def create(self, validated_data):
        user = User(**validated_data)
        user.set_password(user.password)
        user.save()
        user.refresh_from_db()
        return user


class ServiceSerializer(ModelSerializer):
    class Meta:
        model = Service
        fields = ["id", "name", "price", "description", "image"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["image"] = instance.image.url
        return data


class ServicePopularSerializer(ServiceSerializer):
    total = serializers.IntegerField(read_only=True)

    class Meta(ServiceSerializer.Meta):
        fields = ServiceSerializer.Meta.fields + ["total"]


class MedicineCategorySerializer(ModelSerializer):
    class Meta:
        model = MedicineCategory
        fields = "__all__"


class MedicineSerializer(ModelSerializer):
    class Meta:
        model = Medicine
        fields = ["id", "name", "stock", "unit_price"]


class DetailMedicineSerializer(ModelSerializer):
    class Meta:
        model = Medicine
        fields = "__all__"


class FCMDeviceSerializer(ModelSerializer):
    token = serializers.CharField(max_length=255)

    class Meta:
        model = FCMDevice
        fields = ["token", "device_type"]


class PaymentCheckoutSerializer(serializers.Serializer):
    def validate(self, attrs):
        appointment = self.context.get("appointment")
        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise serializers.ValidationError(
                {"err": "Trạng thái lịch khám không hợp lệ"}
            )
        return attrs

    def save(self, **kwargs):
        appointment = self.context.get("appointment")

        service_total = 0
        for s in appointment.services.filter(active=True):
            service_total += s.quantity * s.unit_price

        prescription_total = 0
        for p in appointment.prescription_set.filter(active=True):
            for d in p.details.filter(active=True):
                prescription_total += d.quantity * d.unit_price

        total_amount = service_total + prescription_total
        payment, created = Payment.objects.get_or_create(
            appointment=appointment, defaults={"total_amount": total_amount}
        )
        if (
            not created
            and payment.status == Payment.PaymentStatus.PENDING
            and payment.total_amount != total_amount
        ):
            payment.total_amount = total_amount
            payment.save()
        return payment


class PaymentSerializer(ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = ["id", "status", "total_amount", "items", "created_at", "updated_at"]

    def get_items(self, payment):
        items = []
        for appointment_service in payment.appointment.services.all():
            if not appointment_service.active:
                continue
            items.append(
                {
                    "name": appointment_service.service.name,
                    "quantity": appointment_service.quantity,
                    "unit_price": appointment_service.unit_price,
                    "total": appointment_service.quantity * appointment_service.unit_price,
                    "type": "SERVICE",
                }
            )

        for prescription in payment.appointment.prescription_set.all():
            if not prescription.active:
                continue
            for detail in prescription.details.all():
                if not detail.active:
                    continue
                items.append(
                    {
                        "name": detail.medicine.name,
                        "quantity": detail.quantity,
                        "unit_price": detail.unit_price,
                        "total": detail.quantity * detail.unit_price,
                        "type": "MEDICINE",
                    }
                )

        return items


class ZaloPaySerializer(serializers.Serializer):
    def validate(self, attrs):
        payment = self.context.get("payment")
        if payment.status == Payment.PaymentStatus.PAID:
            raise serializers.ValidationError({"err": "Hóa đơn đã được thanh toán"})
        return attrs

    def save(self, **kwargs):
        payment = self.context.get("payment")

        if payment.total_amount == 0:
            with transaction.atomic():
                locked_payment = (
                    Payment.objects.select_for_update()
                    .select_related("appointment")
                    .get(pk=payment.pk)
                )
                if locked_payment.status == Payment.PaymentStatus.PAID:
                    return None
                locked_payment.status = Payment.PaymentStatus.PAID
                locked_payment.save(update_fields=["status", "updated_at"])

                appointment = locked_payment.appointment
                appointment.status = Appointment.AppointmentStatus.COMPLETED
                appointment.save(update_fields=["status", "updated_at"])

                appointment.prescription_set.filter(active=True).update(
                    status=Prescription.PrescriptionStatus.PAID
                )
            return None

        description = f"Thanh toán lịch khám #{payment.appointment.id}"
        try:
            res = utils.create_order(
                order_id=payment.id,
                amount=int(payment.total_amount),
                description=description,
            )
        except requests.RequestException as exc:
            logger.exception("Failed to create ZaloPay order for payment %s", payment.id)
            raise PaymentGatewayError() from exc

        if res.get("return_code") != 1:
            logger.error(
                "ZaloPay rejected order creation for payment %s: %s",
                payment.id,
                res,
            )
            raise PaymentGatewayError(
                detail={"err": res.get("return_message", "Có lỗi lúc tạo đơn thanh toán")}
            )

        payment.app_trans_id = res.get("app_trans_id")
        payment.save(update_fields=["app_trans_id", "updated_at"])
        return res


class ZaloPayCallbackSerializer(serializers.Serializer):
    def validate(self, attrs):
        valid, data = utils.verify_callback(self.initial_data)
        if not valid:
            raise serializers.ValidationError({"err": "Xác thực callback thất bại"})
        self._callback_data = data
        return attrs

    @transaction.atomic
    def save(self, **kwargs):
        data = self._callback_data
        app_trans_id = data.get("app_trans_id")
        zp_trans_id = data.get("zp_trans_id")
        callback_amount = data.get("amount")

        if not app_trans_id:
            raise serializers.ValidationError({"err": "Thiếu app_trans_id trong callback"})

        try:
            payment = (
                Payment.objects.select_for_update()
                .select_related("appointment")
                .get(app_trans_id=app_trans_id)
            )
        except Payment.DoesNotExist as exc:
            raise serializers.ValidationError(
                {"err": "Không tìm thấy giao dịch thanh toán"}
            ) from exc

        if payment.status == Payment.PaymentStatus.PAID:
            return payment

        if callback_amount is None or int(callback_amount) != int(payment.total_amount):
            logger.warning(
                "ZaloPay amount mismatch for app_trans_id=%s: expected=%s got=%s",
                app_trans_id,
                payment.total_amount,
                callback_amount,
            )
            raise serializers.ValidationError({"err": "Số tiền thanh toán không khớp"})

        payment.status = Payment.PaymentStatus.PAID
        payment.zp_trans_id = (
            str(zp_trans_id) if zp_trans_id is not None else payment.zp_trans_id
        )
        payment.save(update_fields=["status", "zp_trans_id", "updated_at"])

        appointment = payment.appointment
        appointment.status = Appointment.AppointmentStatus.COMPLETED
        appointment.save(update_fields=["status", "updated_at"])
        appointment.prescription_set.filter(active=True).update(
            status=Prescription.PrescriptionStatus.PAID
        )
        return payment
