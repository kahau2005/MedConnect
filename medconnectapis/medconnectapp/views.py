import logging
from typing import TYPE_CHECKING

from django.db.models import (
    Avg,
    Count,
    Prefetch,
    Q,
)
from django.db.models.functions import Round
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django_filters.rest_framework.backends import DjangoFilterBackend
from rest_framework import filters, mixins, parsers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from . import paginators, perms, serializers, utils
from .filters import AppointmentFilter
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
    Service,
    Specialty,
    TestResult,
    User,
)
from .services import DomainError
from .services import reports as report_service
from .services.datetime_utils import build_sargable_bounds
from .services.exceptions import BusinessRuleError

logger = logging.getLogger(__name__)


if TYPE_CHECKING:

    class _ThrottleMixinBase(viewsets.GenericViewSet):
        pass
else:

    class _ThrottleMixinBase:
        pass


class ActionThrottleScopeMixin(_ThrottleMixinBase):
    throttle_scope_map: dict[str, str] = {}

    def get_throttles(self):
        if self.action in self.throttle_scope_map:
            self.throttle_scope = self.throttle_scope_map[self.action]
        return super().get_throttles()


def _prefetch_appointment_items(queryset, *, include_test_result: bool = False):
    service_select = ("test_result", "service") if include_test_result else ("service",)
    return queryset.prefetch_related(
        Prefetch(
            "prescription_set",
            queryset=Prescription.objects.filter(active=True).prefetch_related(
                Prefetch(
                    "details",
                    queryset=PrescriptionDetail.objects.filter(
                        active=True
                    ).select_related("medicine"),
                )
            ),
        ),
        Prefetch(
            "services",
            queryset=AppointmentService.objects.filter(active=True).select_related(
                *service_select
            ),
        ),
    )


class AppointmentViewSet(
    ActionThrottleScopeMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    http_method_names = ["get", "post", "patch", "head", "options"]
    pagination_class = paginators.AppointmentPaginator
    filter_backends = [
        filters.SearchFilter,
        DjangoFilterBackend,
    ]
    filterset_class = AppointmentFilter
    search_fields = [
        "doctor__user__first_name",
        "doctor__user__last_name",
        "diagnosis__name",
        "symptoms",
        "reason",
    ]
    throttle_scope = "appointment"
    throttle_scope_map = {
        "create": "booking",
        "checkout": "checkout",
        "list": "appointment_read",
        "retrieve": "appointment_read",
        "today": "appointment_read",
        "doctors": "appointment_read",
        "partial_update": "appointment_update",
        "prescriptions": "appointment_prescriptions",
        "create_prescription": "appointment_prescriptions",
        "services": "appointment_services_action",
        "create_service": "appointment_services_action",
        "review": "appointment_review",
        "chat_rooms": "appointment_chat_rooms",
    }

    def get_queryset(self):
        user = self.request.user
        if getattr(self, "swagger_fake_view", False) or not user.is_authenticated:
            return Appointment.objects.none()

        queryset = Appointment.objects.filter(active=True).select_related(
            "user", "doctor__user"
        )

        if isinstance(user, User) and user.role == User.UserRole.DOCTOR:
            queryset = queryset.filter(Q(user=user) | Q(doctor__user=user))
        else:
            queryset = queryset.filter(user=user)

        if self.action == "retrieve":
            queryset = _prefetch_appointment_items(
                queryset.select_related("diagnosis"),
                include_test_result=True,
            )
        elif self.action == "checkout":
            queryset = _prefetch_appointment_items(queryset, include_test_result=False)
        elif self.action in ("list", "today"):
            queryset = queryset.order_by("-start", "-id")
        elif self.action == "doctors":
            queryset = queryset.filter(status=Appointment.AppointmentStatus.COMPLETED)
        return queryset

    def get_serializer_class(self):
        if self.action == "retrieve":
            return serializers.DetailAppointmentSerializer
        if self.action in ("update", "partial_update"):
            return serializers.AppointmentUpdateSerializer
        return serializers.AppointmentSerializer

    def get_permissions(self):
        if self.action == "create":
            return [IsAuthenticated()]
        if self.action in ("create_prescription", "create_service"):
            return [perms.AppointmentDoctor()]
        if self.action in ("review", "checkout"):
            return [perms.AppointmentOwner()]
        if self.action == "today":
            return [perms.IsDoctor()]
        return [perms.AppointmentOwnerOrDoctor()]

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    @action(methods=["get"], url_path="doctors", detail=False)
    def doctors(self, request):
        completed_appointments = self.get_queryset()
        doctor_ids = completed_appointments.values_list(
            "doctor_id", flat=True
        ).distinct()
        doctors = Doctor.objects.filter(user_id__in=doctor_ids).select_related("user")
        serializer = serializers.DoctorSerializer(doctors, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="today", detail=False)
    def today(self, request):
        today = timezone.localdate()
        start_dt, end_dt = build_sargable_bounds(today, today)
        queryset = self.get_queryset().filter(
            doctor_id=request.user.id,
            start__gte=start_dt,
            start__lt=end_dt,
            status__in=[
                Appointment.AppointmentStatus.SCHEDULED,
                Appointment.AppointmentStatus.PENDING,
                Appointment.AppointmentStatus.COMPLETED,
            ],
        )
        serializer = serializers.AppointmentSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="prescriptions")
    def prescriptions(self, request, pk=None):
        appointment = self.get_object()
        prescriptions = appointment.prescription_set.filter(
            active=True
        ).prefetch_related(
            Prefetch(
                "details",
                queryset=PrescriptionDetail.objects.filter(
                    active=True
                ).select_related("medicine"),
            )
        )
        return Response(
            serializers.PrescriptionSerializer(prescriptions, many=True).data,
            status=status.HTTP_200_OK,
        )

    @prescriptions.mapping.post
    def create_prescription(self, request, pk=None):
        appointment = self.get_object()
        serializer = serializers.SimplePrescriptionSerializer(
            data=request.data, context={"appointment": appointment}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(appointment=appointment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="services")
    def services(self, request, pk=None):
        appointment = self.get_object()
        appointment_services = appointment.services.filter(
            active=True
        ).select_related("service", "test_result")
        return Response(
            serializers.AppointmentServiceSerializer(
                appointment_services, many=True
            ).data,
            status=status.HTTP_200_OK,
        )

    @services.mapping.post
    def create_service(self, request, pk=None):
        appointment = self.get_object()
        serializer = serializers.AppointmentServiceSerializer(
            data=request.data, context={"appointment": appointment}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(methods=["post"], url_path="checkout", detail=True)
    def checkout(self, request, pk=None):
        appointment = self.get_object()
        serializer = serializers.PaymentCheckoutSerializer(
            data=request.data, context={"appointment": appointment}
        )
        serializer.is_valid(raise_exception=True)
        payment = serializer.save()
        return Response(
            serializers.PaymentSerializer(payment).data, status=status.HTTP_201_CREATED
        )

    @action(methods=["post"], url_path="chat-rooms", detail=True)
    def chat_rooms(self, request, pk=None):
        appointment = self.get_object()
        channel_id = utils.get_or_create_chatroom(appointment)
        return Response(
            {
                "message": "Phòng chat đã được tạo",
                "stream_channel_id": channel_id,
                "stream_channel_type": "messaging",
            },
            status=status.HTTP_201_CREATED,
        )

    @action(methods=["post"], url_path="review", detail=True)
    def review(self, request, pk=None):
        appointment = self.get_object()
        serializer = serializers.ReviewSerializer(
            data=request.data, context={"appointment": appointment}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(appointment=appointment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AppointmentServiceViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = AppointmentService.objects.filter(active=True).select_related(
        "appointment__doctor__user"
    )
    serializer_class = serializers.AppointmentServiceSerializer
    permission_classes = [perms.AppointmentDoctor]
    throttle_scope = "appointment_service"

    @action(methods=["get"], url_path="results", detail=True)
    def test_results(self, request, pk=None):
        appointment_service = self.get_object()
        result = get_object_or_404(
            TestResult, appointment_service=appointment_service
        )
        return Response(
            serializers.TestResultSerializer(result).data,
            status=status.HTTP_200_OK,
        )

    @test_results.mapping.post
    def create_test_result(self, request, pk=None):
        appointment_service = self.get_object()
        serializer = serializers.TestResultSerializer(
            data=request.data,
            context={"request": request, "appointment_service": appointment_service},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class PrescriptionViewSet(
    ActionThrottleScopeMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [perms.AppointmentDoctor]
    serializer_class = serializers.PrescriptionSerializer
    throttle_scope = "prescription"
    throttle_scope_map = {
        "details": "prescription_details",
    }

    def get_queryset(self):
        queryset = Prescription.objects.filter(active=True).select_related(
            "appointment__doctor__user"
        )
        if self.action == "retrieve":
            queryset = queryset.prefetch_related(
                Prefetch(
                    "details",
                    queryset=PrescriptionDetail.objects.filter(
                        active=True
                    ).select_related("medicine"),
                )
            )
        return queryset

    def get_serializer_class(self):
        if self.action == "details":
            return serializers.PrescriptionDetailSerializer
        return serializers.PrescriptionSerializer

    @action(methods=["post"], url_path="details", detail=True)
    def details(self, request, pk=None):
        prescription = self.get_object()
        serializer = serializers.PrescriptionDetailSerializer(
            data=request.data,
            context={"prescription": prescription},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class PrescriptionDetailViewSet(mixins.DestroyModelMixin, viewsets.GenericViewSet):
    queryset = PrescriptionDetail.objects.filter(active=True).select_related(
        "prescription__appointment__doctor__user", "medicine"
    )
    serializer_class = serializers.PrescriptionDetailSerializer
    permission_classes = [perms.AppointmentDoctor]
    throttle_scope = "prescription_details"

    def perform_destroy(self, instance):
        serializers.PrescriptionDetailSerializer(instance).delete(instance)


class DiseaseViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Disease.objects.filter(active=True)
    serializer_class = serializers.DiseaseSerializer
    permission_classes = [perms.IsDoctorOrAdmin]
    throttle_scope = "disease"


class SpecialtyViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = Specialty.objects.filter(active=True)
    serializer_class = serializers.SpecialtySerializer
    throttle_scope = "specialty"


class ServiceViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Service.objects.filter(active=True)
    throttle_scope = "service"

    def get_serializer_class(self):
        if self.action == "retrieve":
            return serializers.DetailServiceSerializer
        return serializers.ServiceSerializer

    @action(methods=["get"], url_path="popular", detail=False)
    def popular_services(self, request):
        popular = (
            self.get_queryset()
            .filter(appointmentservice__active=True)
            .annotate(total=Count("appointmentservice__id"))
            .filter(total__gt=0)
            .order_by("-total")[:5]
        )
        serializer = serializers.ServicePopularSerializer(popular, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class MedicineViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Medicine.objects.filter(active=True)
    permission_classes = [perms.IsDoctorOrAdmin]
    pagination_class = paginators.MedicinePaginator
    throttle_scope = "medicine"
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = {
        "category_id": ["exact"],
    }
    search_fields = ["name"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return serializers.DetailMedicineSerializer
        return serializers.MedicineSerializer


class MedicineCategoryViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = MedicineCategory.objects.filter(active=True)
    serializer_class = serializers.MedicineCategorySerializer
    permission_classes = [perms.IsDoctorOrAdmin]
    throttle_scope = "medicine_category"


class UserViewSet(
    ActionThrottleScopeMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    queryset = User.objects.filter(is_active=True)
    parser_classes = [parsers.MultiPartParser, parsers.JSONParser]
    serializer_class = serializers.UserSerializer
    throttle_scope = "current_user"
    throttle_scope_map = {
        "create": "register",
        "current_user": "current_user",
        "update_current_user": "current_user",
        "patient_profile": "patient_profile",
        "create_patient_profile": "patient_profile",
        "update_patient_profile": "patient_profile",
    }

    def get_permissions(self):
        if self.action == "create":
            return [AllowAny()]
        return [IsAuthenticated()]

    @action(methods=["get"], url_path="current-user", detail=False)
    def current_user(self, request):
        return Response(
            serializers.UserSerializer(request.user).data,
            status=status.HTTP_200_OK,
        )

    @current_user.mapping.patch
    def update_current_user(self, request):
        serializer = serializers.SimpleUserSerializer(
            request.user, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(
        detail=False,
        methods=["get"],
        url_path="current-user/patient-profile",
    )
    def patient_profile(self, request):
        profile = get_object_or_404(
            PatientProfile.objects.select_related("user"), user=request.user
        )
        return Response(
            serializers.PatientProfileSerializer(profile).data,
            status=status.HTTP_200_OK,
        )

    @patient_profile.mapping.post
    def create_patient_profile(self, request):
        if PatientProfile.objects.filter(user=request.user).exists():
            return Response(
                {"err": "Đã có hồ sơ rồi"}, status=status.HTTP_400_BAD_REQUEST
            )
        serializer = serializers.PatientProfileSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(user=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @patient_profile.mapping.patch
    def update_patient_profile(self, request):
        profile = get_object_or_404(
            PatientProfile.objects.select_related("user"), user=request.user
        )
        serializer = serializers.PatientProfileSerializer(
            profile, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(methods=["post"], url_path="register-device", detail=False)
    def register_device(self, request):
        serializer = serializers.FCMDeviceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["token"]
        device_type = serializer.validated_data.get("device_type")

        FCMDevice.objects.update_or_create(
            token=token,
            defaults={"user": request.user, "device_type": device_type, "active": True},
        )
        return Response(status=status.HTTP_200_OK)


class DoctorViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = Doctor.objects.select_related("user", "specialty")
    serializer_class = serializers.DoctorSerializer
    pagination_class = paginators.DoctorPaginator
    filter_backends = [
        filters.OrderingFilter,
        filters.SearchFilter,
        DjangoFilterBackend,
    ]
    filterset_fields = {"specialty_id": ["exact"]}
    search_fields = ["user__first_name", "user__last_name"]
    throttle_scope = "doctor"

    @action(
        methods=["get"], url_path="popular", detail=False, permission_classes=[AllowAny]
    )
    def popular(self, request):
        doctors = (
            self.get_queryset()
            .annotate(
                appointment_count=Count(
                    "doctor_appointments",
                    filter=Q(
                        doctor_appointments__status=Appointment.AppointmentStatus.COMPLETED,
                    ),
                ),
                avg_rating=Round(Avg("doctor_appointments__review__rating"), 2),
            )
            .order_by("-avg_rating", "-appointment_count")[:5]
        )
        serializer = serializers.DoctorSerializer(doctors, many=True)
        return Response(serializer.data)


class PaymentViewSet(viewsets.GenericViewSet):
    queryset = (
        Payment.objects.filter(active=True)
        .select_related("appointment")
        .prefetch_related(
            Prefetch(
                "appointment__services",
                queryset=AppointmentService.objects.filter(active=True).select_related(
                    "service"
                ),
            ),
            Prefetch(
                "appointment__prescription_set",
                queryset=Prescription.objects.filter(active=True).prefetch_related(
                    Prefetch(
                        "details",
                        queryset=PrescriptionDetail.objects.filter(
                            active=True
                        ).select_related("medicine"),
                    )
                ),
            ),
        )
    )
    permission_classes = [perms.AppointmentOwner]
    throttle_scope = "payment"
    serializer_class = serializers.PaymentSerializer

    @action(methods=["post"], url_path="zalopay", detail=True)
    def pay(self, request, pk=None):
        payment = self.get_object()
        serializer = serializers.ZaloPaySerializer(
            data=request.data, context={"payment": payment}
        )
        serializer.is_valid(raise_exception=True)
        res = serializer.save()

        if res is None:
            return Response(
                {
                    "status": Payment.PaymentStatus.PAID,
                    "requires_payment": False,
                    "amount": 0,
                    "message": "Không cần thanh toán",
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                "status": payment.status,
                "requires_payment": True,
                "amount": int(payment.total_amount),
                "order_url": res["order_url"],
                "zp_trans_token": res["zp_trans_token"],
                "app_trans_id": res["app_trans_id"],
            },
            status=status.HTTP_200_OK,
        )

    @action(
        methods=["post"],
        url_path="zalopay-callback",
        detail=False,
        permission_classes=[AllowAny],
        throttle_classes=[],
    )
    def callback(self, request):
        res = {}
        serializer = serializers.ZaloPayCallbackSerializer(data=request.data)
        if not serializer.is_valid():
            res["return_code"] = -1
            res["return_message"] = "Xác thực callback thất bại"
            return Response(res, status=status.HTTP_200_OK)

        try:
            serializer.save()
            res["return_code"] = 1
            res["return_message"] = "Thanh toán thành công"
        except ValidationError, DomainError:
            res["return_code"] = -1
            res["return_message"] = "Dữ liệu thanh toán không hợp lệ"
        except Exception:
            logger.exception("Unexpected error processing ZaloPay callback")
            res["return_code"] = 0
            res["return_message"] = "Có lỗi khi thanh toán"
        return Response(res, status=status.HTTP_200_OK)


class ReportViewSet(viewsets.ViewSet):
    permission_classes = [perms.IsAdmin]
    throttle_scope = "report"
    serializer_class = None

    @staticmethod
    def _parse_positive_int(
        raw: str | None, field_name: str, default: int, max_val: int = 100
    ) -> int:
        if raw is None or raw == "":
            return default
        try:
            val = int(raw)
        except ValueError as exc:
            raise BusinessRuleError(
                f"Tham số {field_name} phải là số nguyên dương"
            ) from exc
        if val < 1 or val > max_val:
            raise BusinessRuleError(
                f"Tham số {field_name} phải nằm trong khoảng 1..{max_val}"
            )
        return val

    @staticmethod
    def _date_range(request):
        return report_service.parse_date_range(
            request.query_params.get("from_date"),
            request.query_params.get("to_date"),
        )

    @action(methods=["get"], url_path="overview", detail=False)
    def overview(self, request):
        from_date, to_date = self._date_range(request)
        data = report_service.get_overview_report(from_date=from_date, to_date=to_date)
        return Response(data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="revenue", detail=False)
    def revenue(self, request):
        from_date, to_date = self._date_range(request)
        granularity = request.query_params.get("granularity", "month")
        data = report_service.get_revenue_report(
            from_date=from_date,
            to_date=to_date,
            granularity=granularity,
        )
        return Response(data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="patients", detail=False)
    def patients(self, request):
        from_date, to_date = self._date_range(request)
        data = report_service.get_patient_demographics_report(
            from_date=from_date, to_date=to_date
        )
        return Response(data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="clinical", detail=False)
    def clinical(self, request):
        from_date, to_date = self._date_range(request)
        limit = self._parse_positive_int(request.query_params.get("limit"), "limit", 10)
        data = report_service.get_clinical_report(
            from_date=from_date, to_date=to_date, limit=limit
        )
        return Response(data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="doctors", detail=False)
    def doctors(self, request):
        from_date, to_date = self._date_range(request)
        limit = self._parse_positive_int(request.query_params.get("limit"), "limit", 10)
        data = report_service.get_doctor_performance_report(
            from_date=from_date, to_date=to_date, limit=limit
        )
        return Response(data, status=status.HTTP_200_OK)

    @action(methods=["get"], url_path="pharmacy", detail=False)
    def pharmacy(self, request):
        from_date, to_date = self._date_range(request)
        limit = self._parse_positive_int(request.query_params.get("limit"), "limit", 10)
        low_stock_threshold = self._parse_positive_int(
            request.query_params.get("low_stock_threshold"),
            "low_stock_threshold",
            20,
            max_val=10000,
        )
        expiring_days = self._parse_positive_int(
            request.query_params.get("expiring_days"),
            "expiring_days",
            15,
            max_val=365,
        )
        data = report_service.get_pharmacy_report(
            from_date=from_date,
            to_date=to_date,
            low_stock_threshold=low_stock_threshold,
            expiring_days=expiring_days,
            limit=limit,
        )
        return Response(data, status=status.HTTP_200_OK)


class StreamViewSet(viewsets.ViewSet):
    serializer_class = None

    @action(
        methods=["get"],
        url_path="token",
        detail=False,
        permission_classes=[IsAuthenticated],
    )
    def token(self, request):
        user_id = str(request.user.id)
        token = utils.get_chat_client().create_token(user_id, expiration=3600)

        return Response(
            {
                "stream_token": token,
                "user_id": user_id,
                "role": request.user.role,
                "full_name": f"{request.user.first_name} {request.user.last_name}".strip(),
            },
            status=status.HTTP_200_OK,
        )
