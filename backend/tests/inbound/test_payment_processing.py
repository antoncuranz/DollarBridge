import datetime

from models import *
from tests.fixtures import *

from sqlmodel import Session, col, select, func
from fastapi.testclient import TestClient
import pytest

from tests.mockclients.actual import MockActualClient
from persistence import require_persisted_id


@pytest.fixture(autouse=True)
def setup(request):
    fixture_name = "sqlite_session" if "sqlite_session" in request.fixturenames else "session"
    session = request.getfixturevalue(fixture_name)
    session.add_all([User(**ALICE_USER), BankAccount(**BANK_ACCOUNT_1), Account(**ACCOUNT_1)])


def test_payment_processing_good_ccy_risk(session: Session, client, balance_service):
    # Arrange
    payment, exchange = _setup_tables(session, [
        {"date": "2024-01-01", "amount_eur":  1000, "amount_usd":  1015, "rate": 1.01},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10250, "rate": 1.02},
        {"date": "2024-01-03", "amount_eur":  2600, "amount_usd":  2691, "rate": 1.03},
        {"date": "2024-01-04", "amount_eur":  4000, "amount_usd":  4180, "rate": 1.04},
        {"date": "2024-01-05", "amount_eur":  8000, "amount_usd":  8440, "rate": 1.05},
    ], exchange_rate=1.1)
    session.commit()

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert (general checks)
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd == payment.amount_usd
    assert balance_service.calc_exchange_remaining(session, exchange) == 0

    # Assert (individual values)
    tx1 = session.exec(select(Transaction).where(Transaction.id == 1)).one()
    assert tx1.fees_and_risk_eur == -77

    tx2 = session.exec(select(Transaction).where(Transaction.id == 2)).one()
    assert tx2.fees_and_risk_eur == -682

    tx3 = session.exec(select(Transaction).where(Transaction.id == 3)).one()
    assert tx3.fees_and_risk_eur == -154

    tx4 = session.exec(select(Transaction).where(Transaction.id == 4)).one()
    assert tx4.fees_and_risk_eur == -200

    tx5 = session.exec(select(Transaction).where(Transaction.id == 5)).one()
    assert tx5.fees_and_risk_eur == -327


def test_payment_processing_bad_ccy_risk(session: Session, client, balance_service):
    # Arrange
    payment, exchange = _setup_tables(session, [
        {"date": "2024-01-01", "amount_eur":  1000, "amount_usd":  1055, "rate": 1.05},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10450, "rate": 1.04},
        {"date": "2024-01-03", "amount_eur":  2600, "amount_usd":  2691, "rate": 1.03},
        {"date": "2024-01-04", "amount_eur":  4000, "amount_usd":  4100, "rate": 1.02},
        {"date": "2024-01-05", "amount_eur":  8000, "amount_usd":  8120, "rate": 1.01},
    ], exchange_rate=1.0)

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert (general checks)
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd == payment.amount_usd
    assert balance_service.calc_exchange_remaining(session, exchange) == 0

    # Assert (individual values)
    tx1 = session.exec(select(Transaction).where(Transaction.id == 1)).one()
    assert tx1.fees_and_risk_eur == 55

    tx2 = session.exec(select(Transaction).where(Transaction.id == 2)).one()
    assert tx2.fees_and_risk_eur == 450

    tx3 = session.exec(select(Transaction).where(Transaction.id == 3)).one()
    assert tx3.fees_and_risk_eur == 91

    tx4 = session.exec(select(Transaction).where(Transaction.id == 4)).one()
    assert tx4.fees_and_risk_eur == 100

    tx5 = session.exec(select(Transaction).where(Transaction.id == 5)).one()
    assert tx5.fees_and_risk_eur == 120


def test_payment_processing_applied_credit(session: Session, client, balance_service):
    # Arrange
    payment, exchange = _setup_tables(session, [
        {"date": "2024-01-01", "amount_eur":  1000, "amount_usd":  1055, "rate": 1.05},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10450, "rate": 1.04},
        {"date": "2024-01-03", "amount_eur":  2600, "amount_usd":  2691, "rate": 1.03},
        {"date": "2024-01-04", "amount_eur":     0, "amount_usd":  4100, "rate": 1.02},
        {"date": "2024-01-05", "amount_eur":  8000, "amount_usd":  8120, "rate": 1.01},
    ], [
        {"date": "2024-01-05", "amount_usd":  4100, "applied_to": 4},
    ], exchange_rate=1.0)

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert (general checks)
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd - 4100 == payment.amount_usd
    assert balance_service.calc_exchange_remaining(session, exchange) == 0

    # Assert (individual values)
    tx1 = session.exec(select(Transaction).where(Transaction.id == 1)).one()
    assert tx1.fees_and_risk_eur == 55

    tx2 = session.exec(select(Transaction).where(Transaction.id == 2)).one()
    assert tx2.fees_and_risk_eur == 450

    tx3 = session.exec(select(Transaction).where(Transaction.id == 3)).one()
    assert tx3.fees_and_risk_eur == 91

    tx4 = session.exec(select(Transaction).where(Transaction.id == 4)).one()
    assert tx4.fees_and_risk_eur == 0

    tx5 = session.exec(select(Transaction).where(Transaction.id == 5)).one()
    assert tx5.fees_and_risk_eur == 120


def test_payment_processing_with_multiple_exchanges(session: Session, client, balance_service):
    # Arrange
    for tx in TRANSACTIONS:
        session.add(Transaction(**tx))
    payment = Payment(**PAYMENT_1)
    session.add(payment)
    ex1 = Exchange(**EXCHANGE_2)
    session.add(ex1)
    ex2 = Exchange(**EXCHANGE_3)
    session.add(ex2)
    session.add(ExchangePayment(**EXCHANGE_PAYMENT_2))
    session.add(ExchangePayment(**EXCHANGE_PAYMENT_3))
    for er in EXCHANGE_RATES:
        session.add(ExchangeRate(**er))

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd == payment.amount_usd
    assert balance_service.calc_exchange_remaining(session, ex1) == 0
    assert balance_service.calc_exchange_remaining(session, ex2) == ex2.amount_usd - (payment.amount_usd - ex1.amount_usd)


def test_payment_processing_with_multiple_exchanges_real_case(session: Session, client: TestClient):
    # Arrange
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_1", date=datetime.date.fromisoformat("2024-09-16"), counterparty="counterparty1",
        description="description1", category="category", amount_usd=182, amount_eur=164, status=2
    ))
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_2", date=datetime.date.fromisoformat("2024-09-16"), counterparty="counterparty2",
        description="description2", category="category", amount_usd=666, amount_eur=600, status=2
    ))
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_3", date=datetime.date.fromisoformat("2024-09-19"), counterparty="counterparty3",
        description="description3", category="category", amount_usd=2996, amount_eur=2677, status=2
    ))
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_4", date=datetime.date.fromisoformat("2024-09-19"), counterparty="counterparty4",
        description="description4", category="category", amount_usd=500, amount_eur=446, status=2
    ))

    payment = Payment(
        id=1, account_id=1, import_id="import_test_pm_1", date=datetime.date.fromisoformat("2024-10-15"), counterparty="Capital One", description="Payment",
        category="generic", amount_usd=4344, status=2
    )
    session.add(payment)

    session.add(Exchange(id=1, date=datetime.date.fromisoformat("2024-09-17"), amount_usd=49789, paid_eur=-1, exchange_rate=Decimal(1.11210), amount_eur=44770))
    session.add(Exchange(id=2, date=datetime.date.fromisoformat("2024-10-16"), amount_usd=26378, paid_eur=-1, exchange_rate=Decimal(1.08890), amount_eur=24224))

    session.add(ExchangePayment(exchange_id=1, payment_id=1, amount=1048))
    session.add(ExchangePayment(exchange_id=2, payment_id=1, amount=3296))

    session.add(ExchangeRate(date=datetime.date.fromisoformat("2024-09-16"), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=Decimal(1.11294)))
    session.add(ExchangeRate(date=datetime.date.fromisoformat("2024-09-19"), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=Decimal(1.11590)))

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd == payment.amount_usd


def test_payment_processing_with_multiple_exchanges_real_case_2(session: Session, client: TestClient):
    # Arrange
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_1", date=datetime.date.fromisoformat("2024-08-10"), counterparty="counterparty1",
        description="description1", category="category", amount_usd=861, amount_eur=788, status=2
    ))
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_2", date=datetime.date.fromisoformat("2024-08-12"), counterparty="counterparty2",
        description="description2", category="category", amount_usd=864, amount_eur=790, status=2
    ))
    session.add(Transaction(
        account_id=1, import_id="import_test_tx_3", date=datetime.date.fromisoformat("2024-08-20"), counterparty="counterparty3",
        description="description3", category="category", amount_usd=880, amount_eur=795, status=2
    ))

    payment = Payment(
        id=1, account_id=1, import_id="import_test_pm_1", date=datetime.date.fromisoformat("2024-09-15"), counterparty="Capital One", description="Payment",
        category="generic", amount_usd=2605, status=2
    )
    session.add(payment)

    session.add(Exchange(id=1, date=datetime.date.fromisoformat("2024-08-06"), amount_usd=27995, paid_eur=-1, exchange_rate=Decimal(1.09219), amount_eur=25632))
    session.add(Exchange(id=2, date=datetime.date.fromisoformat("2024-09-17"), amount_usd=49789, paid_eur=-1, exchange_rate=Decimal(1.11210), amount_eur=44770))

    session.add(ExchangePayment(exchange_id=1, payment_id=1, amount=1903))
    session.add(ExchangePayment(exchange_id=2, payment_id=1, amount=702))

    session.add(ExchangeRate(date=datetime.date.fromisoformat("2024-08-10"), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=Decimal(1.09224)))
    session.add(ExchangeRate(date=datetime.date.fromisoformat("2024-08-12"), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=Decimal(1.09360)))
    session.add(ExchangeRate(date=datetime.date.fromisoformat("2024-08-20"), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=Decimal(1.11276)))

    # Act
    response = client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    # Assert
    sum_eur, sum_usd, payment = _get_sum_eur_usd_and_payment(session, payment.id)

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.PROCESSED
    assert sum_eur == payment.amount_eur
    assert sum_usd == payment.amount_usd


def test_unprocess_payment_success(session: Session, client: TestClient):
    session.add(Transaction.model_validate((TX_1 | {"payment_id": 1, "status": Transaction.Status.PAID.value, "fees_and_risk_eur": 5})))
    session.add(Payment.model_validate((PAYMENT_1 | {"amount_eur": 1000, "status": Payment.Status.PROCESSED.value})))
    session.commit()

    response = client.post("/api/payments/1/unprocess", headers=ALICE_AUTH)

    payment = session.get(Payment, 1)
    tx = session.get(Transaction, 1)
    assert payment is not None and tx is not None

    assert response.status_code == 204
    assert payment.status_enum == Payment.Status.POSTED
    assert payment.amount_eur is None
    assert tx.status_enum == Transaction.Status.POSTED
    assert tx.payment_id is None
    assert tx.fees_and_risk_eur is None


def test_unprocess_payment_rejects_posted_payment(session: Session, client: TestClient):
    session.add(Payment(**PAYMENT_1))
    session.commit()

    response = client.post("/api/payments/1/unprocess", headers=ALICE_AUTH)

    assert response.status_code == 400


def test_delete_pending_payment_success(session: Session, client: TestClient):
    session.add(Payment.model_validate((PAYMENT_1 | {"status": Payment.Status.PENDING.value})))
    session.commit()

    response = client.delete("/api/payments/1", headers=ALICE_AUTH)

    assert response.status_code == 204
    assert session.get(Payment, 1) is None


def test_delete_pending_payment_rejects_processed_payment(session: Session, client: TestClient):
    session.add(Payment.model_validate((PAYMENT_1 | {"amount_eur": 1000, "status": Payment.Status.PROCESSED.value})))
    session.commit()

    response = client.delete("/api/payments/1", headers=ALICE_AUTH)

    assert response.status_code == 400


def test_payment_processing_rolls_back_on_actual_update_failure(sqlite_engine, sqlite_session: Session, sqlite_client):
    payment, _ = _setup_tables(sqlite_session, [
        {"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10250, "rate": 1.02},
    ], exchange_rate=1.1)
    _set_transaction_actual_ids(sqlite_session, [1, 2])

    MockActualClient.fail_on_patch_call = 1

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == 500
    assert len(MockActualClient.patch_calls) == 1
    assert MockActualClient.deleted_transactions == []
    _assert_payment_not_processed(sqlite_engine, payment.id, [1, 2])


def test_payment_processing_persists_new_transaction_actual_id_on_actual_update_failure(sqlite_engine, sqlite_session: Session, sqlite_client):
    payment, _ = _setup_tables(sqlite_session, [
        {"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10250, "rate": 1.02},
    ], exchange_rate=1.1)
    _set_transaction_actual_ids(sqlite_session, [1])

    MockActualClient.fail_on_patch_call = 4

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == 500
    assert len(MockActualClient.created_transactions) == 1
    _assert_payment_not_processed(sqlite_engine, payment.id, [1, 2])
    _assert_transaction_actual_ids(sqlite_engine, {
        1: "actual-tx-1",
        2: MockActualClient.created_transactions[0].id,
    })


def test_payment_processing_rolls_back_on_payment_export_failure(sqlite_engine, sqlite_session: Session, sqlite_client):
    payment, _ = _setup_tables(sqlite_session, [
        {"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10250, "rate": 1.02},
    ], exchange_rate=1.1)
    _set_transaction_actual_ids(sqlite_session, [1, 2])

    MockActualClient.fail_on_payment_create = True

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == 500
    assert len(MockActualClient.patch_calls) > 0
    assert MockActualClient.deleted_transactions == []
    _assert_payment_not_processed(sqlite_engine, payment.id, [1, 2])


def test_payment_processing_deletes_actual_payment_on_final_commit_failure(sqlite_engine, sqlite_session: Session, sqlite_client, monkeypatch):
    payment, _ = _setup_tables(sqlite_session, [
        {"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01},
        {"date": "2024-01-02", "amount_eur": 10000, "amount_usd": 10250, "rate": 1.02},
    ], exchange_rate=1.1)
    _set_transaction_actual_ids(sqlite_session, [1, 2])

    original_commit = sqlite_session.commit

    def fail_commit():
        raise Exception("Final DB commit failed")

    monkeypatch.setattr(sqlite_session, "commit", fail_commit)

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    monkeypatch.setattr(sqlite_session, "commit", original_commit)

    assert response.status_code == 500
    assert len(MockActualClient.created_transactions) == 1
    assert MockActualClient.deleted_transactions == [MockActualClient.created_transactions[0].id]
    _assert_payment_not_processed(sqlite_engine, payment.id, [1, 2])


def test_payment_processing_rejects_partly_covered_payment(sqlite_engine, sqlite_session: Session, sqlite_client):
    payment, _ = _setup_tables(sqlite_session, [{"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01}])
    link = sqlite_session.exec(select(ExchangePayment)).one()
    link.amount -= 1
    sqlite_session.commit()

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == 400
    assert MockActualClient.created_transactions == []
    _assert_payment_not_processed(sqlite_engine, payment.id, [1])


@pytest.mark.parametrize("neutral_tx_eur, expected_status", [(0, 204), (1000, 400)])
def test_payment_processing_requires_matching_neutral_amounts(sqlite_engine, sqlite_session: Session, sqlite_client, neutral_tx_eur, expected_status):
    payment, exchange = _setup_tables(sqlite_session, [
        {"date": "2024-01-01", "amount_eur": neutral_tx_eur, "amount_usd": 2000, "rate": 1},
        {"date": "2024-01-02", "amount_eur": 4000, "amount_usd": 4000, "rate": 1},
        {"date": "2024-01-03", "amount_eur": 4000, "amount_usd": 4000, "rate": 1},
    ], exchange_rate=0.8)
    link = sqlite_session.exec(select(ExchangePayment)).one()
    link.amount = 8000
    sqlite_session.add(Exchange(id=2, amount_usd=2000, exchange_rate=Decimal(0), amount_eur=0, paid_eur=0))
    sqlite_session.add(ExchangePayment(exchange_id=2, payment_id=1, amount=2000))
    sqlite_session.commit()

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == expected_status
    if expected_status == 204:
        transactions = sqlite_session.exec(select(Transaction).order_by(col(Transaction.id))).all()
        assert [tx.fees_and_risk_eur for tx in transactions] == [0, 1000, 1000]
    else:
        assert "($20.00)" in response.json()["detail"] and "($0.00)" in response.json()["detail"]
        _assert_payment_not_processed(sqlite_engine, payment.id, [1, 2, 3])


def test_payment_processing_selects_transactions_by_posting_date(sqlite_session: Session, sqlite_client):
    payment, exchange = _setup_tables(sqlite_session, [
        {"date": "2024-01-14", "amount_eur": 3000, "amount_usd": 3000, "rate": 1},
        {"date": "2024-01-15", "amount_eur": 5000, "amount_usd": 5000, "rate": 1},
    ])
    next_statement, this_statement = sqlite_session.exec(select(Transaction).order_by(col(Transaction.id))).all()
    next_statement.posted_date = datetime.date(2024, 1, 17)
    this_statement.posted_date = datetime.date(2024, 1, 15)
    payment.amount_usd = 5000
    sqlite_session.exec(select(ExchangePayment)).one().amount = 5000
    sqlite_session.commit()

    response = sqlite_client.post(f"/api/payments/{payment.id}/process", headers=ALICE_AUTH)

    assert response.status_code == 204
    assert this_statement.status_enum == Transaction.Status.PAID
    assert next_statement.status_enum == Transaction.Status.POSTED


@pytest.mark.parametrize("failing_call", ["patch_transaction", "delete_transaction"])
def test_unprocess_can_be_repeated_after_actual_failure(sqlite_engine, sqlite_session: Session, sqlite_client, monkeypatch, failing_call):
    payment, _ = _setup_tables(sqlite_session, [{"date": "2024-01-01", "amount_eur": 1000, "amount_usd": 1015, "rate": 1.01}])
    _set_transaction_actual_ids(sqlite_session, [1])
    url = f"/api/payments/{payment.id}"
    assert sqlite_client.post(f"{url}/process", headers=ALICE_AUTH).status_code == 204

    def fail(*_):
        raise Exception("Actual unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(MockActualClient, failing_call, fail)
        assert sqlite_client.post(f"{url}/unprocess", headers=ALICE_AUTH).status_code == 500

    with Session(sqlite_engine) as session:
        failed_payment = session.exec(select(Payment)).one()
        assert failed_payment.status_enum == Payment.Status.PROCESSED
        assert failed_payment.actual_id is not None

    assert sqlite_client.post(f"{url}/unprocess", headers=ALICE_AUTH).status_code == 204
    _assert_payment_not_processed(sqlite_engine, payment.id, [1])
    assert sqlite_client.post(f"{url}/process", headers=ALICE_AUTH).status_code == 204


def _setup_tables(session: Session, transactions, credits=[], exchange_rate=1.0):
    for i, tx in enumerate(transactions):
        session.add(Transaction(
            id=i+1, account_id=1, import_id=f"import_test_tx_{i}", date=_parse_date(tx["date"]), counterparty="counterparty", status=2,
            description="description", category="category", amount_usd=tx["amount_usd"], amount_eur=tx["amount_eur"]
        ))
        session.add(ExchangeRate(date=_parse_date(tx["date"]), source=ExchangeRate.Source.EXCHANGERATESIO.value, exchange_rate=tx["rate"]))

    for i, credit in enumerate(credits):
        model = Credit(
            id=i+1, account_id=1, import_id=f"import_test_credit_{i}", date=_parse_date(credit["date"]), counterparty="counterparty",
            description="description", category="category", amount_usd=credit["amount_usd"]
        )
        session.add(model)
        session.add(CreditTransaction(credit_id=require_persisted_id(model), transaction_id=credit["applied_to"], amount=credit["amount_usd"]))

    sum_usd = sum(tx["amount_usd"] for tx in transactions) - sum(credit["amount_usd"] for credit in credits)

    exchange = Exchange(**(EXCHANGE_1 | {"date": _parse_date(EXCHANGE_1["date"])}))

    exchange.amount_usd = sum_usd
    exchange.exchange_rate = Decimal(exchange_rate)
    exchange.amount_eur = round(Decimal(exchange.amount_usd) / exchange.exchange_rate)
    session.add(exchange)

    payment = Payment(**(PAYMENT_1 | {"date": _parse_date(PAYMENT_1["date"])}))

    payment.amount_usd = sum_usd
    session.add(payment)

    ep = ExchangePayment(**EXCHANGE_PAYMENT_1)

    ep.amount = sum_usd
    session.add(ep)

    return payment, exchange


def _set_transaction_actual_ids(session: Session, transaction_ids):
    for tx_id in transaction_ids:
        tx = session.exec(select(Transaction).where(Transaction.id == tx_id)).one()
        tx.actual_id = f"actual-tx-{tx_id}"
        session.add(tx)

    session.commit()


def _assert_payment_not_processed(engine, payment_id: int, transaction_ids):
    with Session(engine) as session:
        payment = session.exec(select(Payment).where(Payment.id == payment_id)).one()
        transactions = session.exec(select(Transaction).where(col(Transaction.id).in_(transaction_ids))).all()

        assert payment.status_enum == Payment.Status.POSTED
        assert payment.amount_eur is None
        assert payment.actual_id is None

        for tx in transactions:
            assert tx.status_enum == Transaction.Status.POSTED
            assert tx.payment_id is None
            assert tx.fees_and_risk_eur is None


def _assert_transaction_actual_ids(engine, transaction_actual_ids):
    with Session(engine) as session:
        for tx_id, actual_id in transaction_actual_ids.items():
            tx = session.exec(select(Transaction).where(Transaction.id == tx_id)).one()
            assert tx.actual_id == actual_id


def _get_sum_eur_usd_and_payment(session: Session, payment_id: int | None):
    if payment_id is None:
        raise ValueError("Payment has no persisted ID")
    sum_eur = session.exec(
        select(func.sum(col(Transaction.amount_eur) + col(Transaction.fees_and_risk_eur)))
        .where(Transaction.payment_id == payment_id)
    ).one()
    sum_usd = session.exec(select(func.sum(Transaction.amount_usd)).where(Transaction.payment_id == payment_id)).one()
    payment = session.exec(select(Payment)).one()
    
    return sum_eur, sum_usd, payment


def _parse_date(value: str | datetime.date):
    if isinstance(value, datetime.date):
        return value

    return datetime.date.fromisoformat(value)
