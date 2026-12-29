import re

import nh3
from django.utils import timezone
from PIL import Image
from rest_framework import serializers
from rest_framework.serializers import ModelSerializer

from medconnectapp.services import appointments as appointment_service
from medconnectapp.services import payments as payment_service
from medconnectapp.services import prescriptions as prescription_service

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


def _reject_html(
    attrs: dict, fields: tuple[str, ...], error_msg: str = "Dữ liệu không hợp lệ"
):
    for field in fields:
        value = attrs.get(field)
        if isinstance(value, str) and nh3.is_html(value):
            raise serializers.ValidationError({"err": error_msg})


class PrescriptionDetailSerializer(ModelSerializer):
    medicine = serializers.PrimaryKeyRelatedField(
        queryset=Medicine.objects.filter(active=True),
        required=True,
    )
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

    def create(self, validated_data):
        return prescription_service.add_prescription_detail(
            prescription=self.context["prescription"],
            medicine=validated_data["medicine"],
            quantity=validated_data["quantity"],
            dose=validated_data["dose"],
            frequency=validated_data["frequency"],
            duration_day=validated_data["duration_day"],
            instruction=validated_data.get("instruction"),
        )

    def delete(self, instance):
        prescription_service.remove_prescription_detail(detail=instance)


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

    def create(self, validated_data):
        appointment = validated_data.get("appointment") or self.context["appointment"]
        return prescription_service.create_prescription(appointment=appointment)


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
        data["avatar"] = (
            user.avatar.url if hasattr(user.avatar, "url") else str(user.avatar)
        )
        return data


class AppointmentSerializer(ModelSerializer):
    doctor_info = DoctorSerializer(source="doctor", read_only=True)

    class Meta:
        extra_kwargs = {
            "id": {"read_only": True},
            "user": {"read_only": True},
            "status": {"read_only": True},
            "active": {"read_only": True},
            "end": {"read_only": True},
            "symptoms": {"read_only": True},
            "diagnosis": {"read_only": True},
            "updated_at": {"read_only": True},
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
            "end",
            "reason",
            "symptoms",
            "diagnosis",
            "updated_at",
        ]

    def validate(self, attrs):
        _reject_html(attrs, ("reason", "symptoms"))
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        patient = validated_data.get("user") or (request.user if request else None)
        if patient is None:
            raise serializers.ValidationError({"err": "Thiếu thông tin người dùng"})
        return appointment_service.book_appointment(
            patient=patient,
            doctor=validated_data["doctor"],
            start=validated_data["start"],
            reason=validated_data.get("reason"),
        )


class AppointmentUpdateSerializer(AppointmentSerializer):
    updated_at = serializers.DateTimeField(required=False)
    draft_id = serializers.IntegerField(min_value=1, required=False, write_only=True)
    selected_item_ids = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False,
        required=False,
        write_only=True,
    )
    accept_new_messages = serializers.BooleanField(
        required=False, default=False, write_only=True
    )

    class Meta(AppointmentSerializer.Meta):
        fields = AppointmentSerializer.Meta.fields + [
            "draft_id",
            "selected_item_ids",
            "accept_new_messages",
        ]
        extra_kwargs = {
            "id": {"read_only": True},
            "user": {"read_only": True},
            "doctor": {"read_only": True},
            "start": {"read_only": True},
            "end": {"read_only": True},
            "active": {"read_only": True},
            "reason": {"read_only": True},
            "status": {"read_only": False},
            "symptoms": {"read_only": False},
            "diagnosis": {"read_only": False},
        }

    def validate_accept_new_messages(self, value):
        if "accept_new_messages" in self.initial_data and not isinstance(
            self.initial_data["accept_new_messages"], bool
        ):
            raise serializers.ValidationError("Phải là giá trị boolean.")
        return value

    def update(self, instance, validated_data):
        return appointment_service.update_appointment(
            appointment=instance,
            actor=self.context["request"].user,
            new_status=validated_data.get("status"),
            symptoms=validated_data.get("symptoms"),
            diagnosis=validated_data.get("diagnosis"),
            has_symptoms="symptoms" in validated_data,
            has_diagnosis="diagnosis" in validated_data,
            expected_updated_at=validated_data.get("updated_at"),
            draft_id=validated_data.get("draft_id"),
            selected_item_ids=validated_data.get("selected_item_ids"),
            accept_new_messages=validated_data.get("accept_new_messages", False),
        )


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

    def validate_comment(self, value):
        if value and nh3.is_html(value):
            raise serializers.ValidationError({"err": "Comment không hợp lệ"})
        return value

    def create(self, validated_data):
        appointment = validated_data.get("appointment") or self.context["appointment"]
        return appointment_service.create_review(
            appointment=appointment,
            rating=validated_data["rating"],
            comment=validated_data.get("comment"),
        )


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
        _reject_html(attrs, ("conclusion",))
        return attrs

    def create(self, validated_data):
        return appointment_service.create_test_result(
            appointment_service=self.context["appointment_service"],
            tested_by=self.context["request"].user.doctor_profile,
            result_type=validated_data.get("result_type", TestResult.ResultType.OTHER),
            result_data=validated_data.get("result_data"),
            conclusion=validated_data.get("conclusion"),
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
        return appointment_service.add_appointment_service(
            appointment=self.context["appointment"],
            service=validated_data["service"],
            quantity=validated_data["quantity"],
        )

    def update(self, instance, validated_data):
        return appointment_service.update_appointment_service(
            appointment_service=instance,
            service=validated_data.get("service"),
            quantity=validated_data.get("quantity"),
            active=validated_data.get("active"),
        )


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
            data["image"] = (
                instance.image.url
                if hasattr(instance.image, "url")
                else str(instance.image)
            )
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
        _reject_html(attrs, ("allergies", "chronic_diseases", "address"))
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
        _reject_html(attrs, ("first_name", "last_name"))
        return attrs


class UserSerializer(SimpleUserSerializer):
    class Meta(SimpleUserSerializer.Meta):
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
        _reject_html(attrs, ("username",))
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
        if instance.image:
            data["image"] = (
                instance.image.url
                if hasattr(instance.image, "url")
                else str(instance.image)
            )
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
    def create(self, validated_data):
        return payment_service.checkout_appointment(
            appointment=self.context["appointment"]
        )


class PaymentSerializer(ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            "id",
            "status",
            "total_amount",
            "items",
            "paid_at",
            "created_at",
            "updated_at",
        ]

    def get_items(self, payment):
        items = []
        for appointment_service_item in payment.appointment.services.all():
            if not appointment_service_item.active:
                continue
            items.append(
                {
                    "name": appointment_service_item.service.name,
                    "quantity": appointment_service_item.quantity,
                    "unit_price": appointment_service_item.unit_price,
                    "total": appointment_service_item.quantity
                    * appointment_service_item.unit_price,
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
    def save(self, **kwargs):
        return payment_service.initiate_zalopay_payment(payment=self.context["payment"])


class ZaloPayCallbackSerializer(serializers.Serializer):
    def create(self, validated_data):
        return payment_service.process_zalopay_callback(raw_payload=self.initial_data)
