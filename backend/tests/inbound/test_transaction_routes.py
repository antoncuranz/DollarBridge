from models import Account, Credit, User, Transaction, BankAccount
from tests.fixtures import ACCOUNT_1, ALICE_AUTH, ALICE_USER, BOB_AUTH, BOB_USER, CREDIT_1, TX_1, BANK_ACCOUNT_1

from sqlmodel import Session, select
from fastapi.testclient import TestClient
import pytest


@pytest.fixture(autouse=True)
def setup(session: Session):
    session.add_all([User(**ALICE_USER), BankAccount(**BANK_ACCOUNT_1), Account(**ACCOUNT_1)])


def test_get_all_transactions(session: Session, client: TestClient):
    # TODO
    # Arrange

    # Act
    response = client.get("/api/accounts", headers=ALICE_AUTH)
    parsed = response.json()

    # Assert
    assert len(parsed) == 1
    assert parsed[0]["actual_id"] == ACCOUNT_1["actual_id"]
    assert parsed[0]["name"] == ACCOUNT_1["name"]
    assert parsed[0]["institution"] == ACCOUNT_1["institution"]


def test_clear_transaction_amount_eur(session: Session, client: TestClient):
    # Arrange
    session.add(Transaction(**TX_1))
    assert session.exec(select(Transaction).where(Transaction.id == 1)).one().amount_eur is not None

    # Act
    response = client.put("/api/transactions/1", headers=ALICE_AUTH)

    # Assert
    assert response.status_code == 204
    assert session.exec(select(Transaction).where(Transaction.id == 1)).one().amount_eur is None


def test_paid_transaction_amount_cannot_be_changed(session: Session, client: TestClient):
    session.add(Transaction.model_validate(TX_1 | {"status": Transaction.Status.PAID.value}))
    session.commit()

    single = client.put("/api/transactions/1?amount_eur=1", headers=ALICE_AUTH)
    batch = client.put("/api/transactions/amounts", json=[{"id": 1, "amount_eur": 1}], headers=ALICE_AUTH)

    assert (single.status_code, batch.status_code) == (400, 400)
    transaction = session.get(Transaction, 1)
    assert transaction is not None and transaction.amount_eur == TX_1["amount_eur"]


def test_transaction_of_another_user_cannot_be_changed(session: Session, client: TestClient):
    session.add_all([User(**BOB_USER), Transaction(**TX_1), Credit(**CREDIT_1)])
    session.commit()

    amount = client.put("/api/transactions/1?amount_eur=1", headers=BOB_AUTH)
    credit = client.put("/api/credits/1?transaction=1&amount=1", headers=BOB_AUTH)

    assert (amount.status_code, credit.status_code) == (404, 404)
    transaction = session.get(Transaction, 1)
    assert transaction is not None and transaction.amount_eur == TX_1["amount_eur"]
