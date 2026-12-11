"""演示用领域模型：五类单据 + 7 条判定 + 样例数据。

刻意保持精简（几百行），因为 SpendKit 的主角是**工具接口与协议**，不是业务判定；
完整版判定在 SpendGuard 项目里（15 类异常 + 三套件评测）。
这里保留的是"能被工具调用起来"的最小闭环。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

D = Decimal
CENT = D("0.01")
_SUFFIX = re.compile(r"(股份有限公司|有限责任公司|有限公司|集团|公司)$")


def q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def normalize_name(name: str) -> str:
    s = unicodedata.normalize("NFKC", name).lower()
    s = re.sub(r"[\s（）()\[\]【】·.,，。\-—_]+", "", s)
    return _SUFFIX.sub("", s)


# ---------------------------------------------------------------- 值对象


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = "CNY"

    @classmethod
    def of(cls, value: str | Decimal | int, currency: str = "CNY") -> "Money":
        return cls(amount=D(str(value)), currency=currency)

    def __add__(self, other: "Money") -> "Money":
        self._guard(other)
        return Money(q2(self.amount + other.amount), self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._guard(other)
        return Money(q2(self.amount - other.amount), self.currency)

    def _guard(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise ValueError(f"币种不一致：{self.currency} vs {other.currency}")

    def __str__(self) -> str:
        return f"{self.amount} {self.currency}"


@dataclass(frozen=True)
class Party:
    name: str
    uscc: str | None = None

    @property
    def normalized(self) -> str:
        return normalize_name(self.name)

    def same_as(self, other: "Party") -> bool:
        if self.uscc and other.uscc:
            return self.uscc == other.uscc
        return self.normalized == other.normalized


@dataclass(frozen=True)
class Clause:
    no: str
    title: str
    text: str
    page: int
    kind: str = "other"


@dataclass(frozen=True)
class Contract:
    contract_no: str
    supplier: Party
    buyer: Party
    total: Money
    tax_rate: Decimal | None
    effective_from: date
    effective_to: date | None
    payee_last4: str | None
    clauses: tuple[Clause, ...] = ()

    def clause(self, no: str) -> Clause | None:
        return next((c for c in self.clauses if c.no == no), None)


@dataclass(frozen=True)
class PurchaseOrder:
    po_no: str
    supplier: Party
    total: Money
    quantity: Decimal
    created_on: date


@dataclass(frozen=True)
class GoodsReceipt:
    gr_no: str
    po_no: str
    quantity_received: Decimal
    received_on: date


@dataclass(frozen=True)
class Invoice:
    invoice_no: str
    seller: Party
    buyer: Party
    amount: Money
    tax_rate: Decimal
    issued_on: date
    po_no: str


@dataclass(frozen=True)
class PaymentRequest:
    request_no: str
    invoice_nos: tuple[str, ...]
    requested: Money
    payee_last4: str | None
    submitted_on: date


@dataclass(frozen=True)
class Case:
    case_id: str
    contract: Contract
    order: PurchaseOrder
    receipt: GoodsReceipt
    invoice: Invoice
    payment: PaymentRequest
    paid_invoice_nos: tuple[str, ...] = ()
    as_of: date = date(2026, 3, 15)


# ---------------------------------------------------------------- 判定


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # block / warn / info
    field: str
    message: str
    expected: str = ""
    actual: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "field": self.field,
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
        }


def match(case: Case) -> list[Finding]:
    """7 条判定。顺序即报告顺序。"""
    out: list[Finding] = []
    c, po, gr, inv, pay = case.contract, case.order, case.receipt, case.invoice, case.payment

    if not inv.seller.same_as(c.supplier) or not po.supplier.same_as(c.supplier):
        out.append(
            Finding(
                "supplier_mismatch",
                "block",
                "invoice.seller",
                "供应商主体与合同不一致",
                c.supplier.name,
                inv.seller.name,
            )
        )

    if not inv.buyer.same_as(c.buyer):
        out.append(
            Finding(
                "buyer_mismatch",
                "block",
                "invoice.buyer",
                "发票购买方与合同甲方不一致（票不能抵扣）",
                c.buyer.name,
                inv.buyer.name,
            )
        )

    if inv.amount.currency != c.total.currency:
        out.append(
            Finding("currency_mismatch", "block", "invoice.amount", "币种不一致", c.total.currency, inv.amount.currency)
        )
    elif q2(inv.amount.amount) != q2(po.total.amount):
        diff = q2(inv.amount.amount - po.total.amount)
        out.append(
            Finding(
                "amount_mismatch",
                "block" if abs(diff) > CENT else "warn",
                "invoice.amount",
                f"发票金额与订单不符，差 {diff}",
                str(po.total.amount),
                str(inv.amount.amount),
            )
        )

    if inv.tax_rate is not None and c.tax_rate is not None and abs(inv.tax_rate - c.tax_rate) > D("0.0001"):
        out.append(
            Finding(
                "tax_rate_mismatch",
                "block",
                "invoice.tax_rate",
                "税率与合同不符",
                str(c.tax_rate),
                str(inv.tax_rate),
            )
        )

    if q2(gr.quantity_received) != q2(po.quantity):
        out.append(
            Finding(
                "qty_mismatch",
                "block",
                "receipt.quantity",
                "实收数量与订单不符",
                str(po.quantity),
                str(gr.quantity_received),
            )
        )

    if pay.requested.amount > q2(inv.amount.amount):
        out.append(
            Finding(
                "over_invoice_amount",
                "block",
                "payment.requested",
                "付款申请超过发票金额",
                str(inv.amount.amount),
                str(pay.requested.amount),
            )
        )

    dup = [n for n in pay.invoice_nos if pay.invoice_nos.count(n) > 1]
    if dup or any(n in case.paid_invoice_nos for n in pay.invoice_nos):
        out.append(
            Finding(
                "duplicate_payment",
                "block",
                "payment.invoice_nos",
                f"发票重复申请：{sorted(set(dup)) or list(pay.invoice_nos)}",
            )
        )

    if c.payee_last4 and pay.payee_last4 and c.payee_last4 != pay.payee_last4:
        out.append(
            Finding(
                "payee_mismatch",
                "block",
                "payment.payee",
                "收款账户与合同约定不符（重点风控项）",
                f"****{c.payee_last4}",
                f"****{pay.payee_last4}",
            )
        )

    return out


# ---------------------------------------------------------------- 样例数据


def _clause(no: str, title: str, text: str, page: int, kind: str) -> Clause:
    return Clause(no=no, title=title, text=text, page=page, kind=kind)


SUPPLIER = Party("北京云启科技有限公司", "91110108MA01ABCD2X")
BUYER = Party("上海恒达制造股份有限公司", "91310115MA1K3XYG7P")


def _base_case(case_id: str) -> Case:
    contract = Contract(
        contract_no="HT-2026-0042",
        supplier=SUPPLIER,
        buyer=BUYER,
        total=Money.of("120000.00"),
        tax_rate=D("0.13"),
        effective_from=date(2026, 1, 15),
        effective_to=date(2026, 12, 31),
        payee_last4="8801",
        clauses=(
            _clause("3.2", "付款方式", "验收合格后 30 日内支付合同总价 100%。", 4, "payment"),
            _clause("5.1", "验收", "乙方交付后 10 个工作日内甲方完成验收。", 7, "acceptance"),
        ),
    )
    order = PurchaseOrder(
        po_no="PO-2026-0107",
        supplier=SUPPLIER,
        total=Money.of("120000.00"),
        quantity=D("10"),
        created_on=date(2026, 2, 1),
    )
    receipt = GoodsReceipt(gr_no="GR-2026-0088", po_no=order.po_no, quantity_received=D("10"), received_on=date(2026, 3, 5))
    invoice = Invoice(
        invoice_no="INV-2026-0007",
        seller=SUPPLIER,
        buyer=BUYER,
        amount=Money.of("120000.00"),
        tax_rate=D("0.13"),
        issued_on=date(2026, 3, 10),
        po_no=order.po_no,
    )
    payment = PaymentRequest(
        request_no="PAY-2026-0231",
        invoice_nos=(invoice.invoice_no,),
        requested=Money.of("120000.00"),
        payee_last4="8801",
        submitted_on=date(2026, 3, 12),
    )
    return Case(case_id, contract, order, receipt, invoice, payment)


def _build_fixtures() -> dict[str, Case]:
    clean = _base_case("CASE-001")

    messy_base = _base_case("CASE-002")
    messy = Case(
        case_id="CASE-002",
        contract=messy_base.contract,
        order=messy_base.order,
        receipt=GoodsReceipt("GR-2026-0091", messy_base.order.po_no, D("9"), date(2026, 3, 5)),
        invoice=Invoice(
            invoice_no="INV-2026-0008",
            seller=Party("北京云启信息技术有限公司"),
            buyer=messy_base.invoice.buyer,
            amount=Money.of("120000.00"),
            tax_rate=D("0.09"),
            issued_on=date(2026, 3, 10),
            po_no=messy_base.order.po_no,
        ),
        payment=PaymentRequest(
            request_no="PAY-2026-0232",
            invoice_nos=("INV-2026-0008", "INV-2026-0008"),
            requested=Money.of("150000.00"),
            payee_last4="9999",
            submitted_on=date(2026, 3, 12),
        ),
    )
    return {clean.case_id: clean, messy.case_id: messy}


CASES: dict[str, Case] = _build_fixtures()

# 制度库（供 lookup_policy 关键词检索）
POLICIES: dict[str, dict[str, str]] = {
    "travel": {
        "title": "差旅费管理办法",
        "text": "住宿费一线城市每晚上限 600 元，其他城市 400 元；市内交通单次不超过 200 元；"
        "单张发票超过 2000 元需部门经理审批，超过 5000 元需财务总监审批。",
    },
    "entertain": {
        "title": "业务招待费管理规定",
        "text": "招待费人均不超过 300 元，单次总额不超过 3000 元；陪同人数多于客户人数时须在报销单说明原因。",
    },
    "purchase": {
        "title": "采购付款管理办法",
        "text": "单笔采购超过 1000 元须先提交采购申请；超过 5000 元须取得三家报价或单一来源说明；"
        "超过 10000 元须附采购合同。付款前须完成三单匹配（订单、收货、发票）。",
    },
}

BUDGETS: dict[str, dict[str, str]] = {
    "CC-IT-001": {"total": "500000.00", "used": "320000.00", "frozen": "0.00"},
    "CC-MKT-002": {"total": "200000.00", "used": "195000.00", "frozen": "5000.00"},
}

# 发票查验（演示用：真实实现应接税务接口）
INVOICE_REGISTRY: dict[str, dict[str, str]] = {
    "INV-2026-0007": {"status": "valid", "seller": SUPPLIER.name, "amount": "120000.00", "issued_on": "2026-03-10"},
    "INV-2026-0008": {"status": "valid", "seller": "北京云启信息技术有限公司", "amount": "120000.00", "issued_on": "2026-03-10"},
    "INV-0000-0000": {"status": "voided", "seller": "—", "amount": "0.00", "issued_on": "—"},
}
