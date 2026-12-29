from rest_framework import status
from rest_framework.exceptions import APIException


class DomainError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "domain_error"
    default_detail = {"err": "Yêu cầu không hợp lệ"}

    def __init__(self, message: str | None = None, *, code: str | None = None):
        detail = {"err": message} if message is not None else self.default_detail
        super().__init__(detail=detail, code=code or self.default_code)


class BusinessRuleError(DomainError):
    default_code = "business_rule_violation"


class InvalidStateTransitionError(DomainError):
    default_code = "invalid_state_transition"


class InsufficientStockError(DomainError):
    default_code = "insufficient_stock"


class PaymentGatewayError(DomainError):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_code = "payment_gateway_error"
    default_detail = {"err": "Lỗi kết nối cổng thanh toán ZaloPay"}


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"

    def __init__(self, message: str, *, code: str):
        super().__init__(detail={"code": code, "detail": message}, code=code)
