import datetime

import pytest
from plaid.model.transaction import Transaction as PlaidTransaction
from plaid.model.removed_transaction import RemovedTransaction
from sqlmodel import Session, select

from data_import.business.plaid_importer import PlaidImporter
from data_import.dataaccess.dataimport_repository import DataImportRepository
from models import User, Account, PlaidAccount, PlaidConnection, BankAccount, Transaction, Credit, CreditTransaction
from tests.fixtures import *


@pytest.fixture(autouse=True)
def setup(session: Session):
    account = Account(**ACCOUNT_1)
    account.plaid_account_id = 1
    session.add_all([User(**ALICE_USER), account, BankAccount(**BANK_ACCOUNT_1), PlaidConnection(**PLAID_CONNECTION_1), PlaidAccount(**PLAID_ACCOUNT_1)])


def _create_plaid_tx(account_id: str, amount: float, transaction_id: str, date: datetime.date, pending: bool):
    return PlaidTransaction(account_id=account_id, amount=amount, iso_currency_code=None, unofficial_currency_code=None,
                category=None, category_id=None, date=date, location=None, name="Description", merchant_name="Merchant Name",
                payment_meta=None, pending=pending, pending_transaction_id=None, account_owner=None,
                transaction_id=transaction_id, authorized_date=None, authorized_datetime=None, datetime=None,
                payment_channel=None, transaction_code=None, counterparties=[], _check_type=False)


def test_import_transactions(mocker, session: Session):
    # Arrange
    account = session.exec(select(Account).where(User.id == 1)).one()
    assert len(session.exec(select(Transaction)).all()) == 0

    added = [
        _create_plaid_tx(account_id="plaid-account-1", amount=12.34, date=datetime.date(2025, 1, 3), pending=True, transaction_id="plaid-tx-3"),
        _create_plaid_tx(account_id="plaid-account-1", amount=43.21, date=datetime.date(2025, 1, 2), pending=False, transaction_id="plaid-tx-2"),
        _create_plaid_tx(account_id="plaid-account-1", amount=12.34, date=datetime.date(2025, 1, 1), pending=False, transaction_id="plaid-tx-1")
        # create_plaid_tx(account_id="plaid-account-2", amount=12.34, date=datetime.date(2025, 1, 2), pending=False, transaction_id="plaid-tx-4")
    ]
    modified: list[dict] = []
    removed: list[dict] = [
        # RemovedTransaction()
    ]
    next_cursor = "cursor-1000"

    plaid_service_mock = mocker.Mock()
    plaid_service_mock.sync_transactions.return_value = added, modified, removed, next_cursor
    under_test = PlaidImporter(DataImportRepository(), plaid_service_mock)

    
    # Act
    under_test.import_transactions(session, account)

    # Assert
    transactions = session.exec(select(Transaction)).all()
    assert len(transactions) == 3
    assert transactions[0].amount_usd == 1234
    assert transactions[0].status == Transaction.Status.POSTED.value
    assert transactions[1].amount_usd == 4321
    assert transactions[1].status == Transaction.Status.POSTED.value
    assert transactions[2].amount_usd == 1234
    assert transactions[2].status == Transaction.Status.PENDING.value
    # the posting date is only known once a transaction has posted
    assert transactions[0].posted_date == datetime.date(2025, 1, 1)
    assert transactions[2].posted_date is None


def test_pending_transactions(mocker, session: Session):
    # Arrange (general)
    account = session.exec(select(Account)).one()
    assert len(session.exec(select(Transaction)).all()) == 0
    
    plaid_service_mock = mocker.Mock()
    under_test = PlaidImporter(DataImportRepository(), plaid_service_mock)
    
    # Arrange 1
    pending = _create_plaid_tx(account_id="plaid-account-1", amount=12.34, date=datetime.date(2025, 1, 3), pending=True, transaction_id="plaid-tx-1")
    plaid_service_mock.sync_transactions.return_value = [pending], [], [], None

    # Act 1
    under_test.import_transactions(session, account)

    # Assert 1
    persisted = session.exec(select(Transaction)).one()
    assert persisted.amount_usd == 1234
    assert persisted.amount_eur is None
    assert persisted.status == Transaction.Status.PENDING.value
    
    # Act 2
    persisted.amount_eur = 1000
    session.add(persisted)

    # Arrange 3
    posted = _create_plaid_tx(account_id="plaid-account-1", amount=12.34, date=datetime.date(2025, 1, 3), pending=False, transaction_id="plaid-tx-2")
    posted.pending_transaction_id = "plaid-tx-1"
    removed = RemovedTransaction(account_id="plaid-account-1", transaction_id=pending.transaction_id)
    plaid_service_mock.sync_transactions.return_value = [posted], [], [removed], None
    
    # Act 3
    under_test.import_transactions(session, account)

    # Assert 3
    persisted = session.exec(select(Transaction)).one()
    assert persisted.amount_usd == 1234
    assert persisted.amount_eur == 1000
    assert persisted.status == Transaction.Status.POSTED.value


@pytest.mark.parametrize("posted_amount, expected_credit", [(12.34, 500), (3.00, 300), (None, None)])
def test_removed_pending_transaction_with_applied_credit(mocker, session: Session, posted_amount, expected_credit):
    # Arrange
    account = session.exec(select(Account)).one()
    session.add(Transaction(
        id=100, account_id=1, import_id="pending", date=datetime.date(2025, 1, 3), counterparty="c", description="d",
        amount_usd=1234, amount_eur=600, status=Transaction.Status.PENDING.value,
    ))
    session.add(Credit(**CREDIT_1))
    session.commit()
    session.add(CreditTransaction(credit_id=1, transaction_id=100, amount=500))
    session.commit()

    added = []
    if posted_amount is not None:
        posted = _create_plaid_tx("plaid-account-1", posted_amount, "posted", datetime.date(2025, 1, 4), False)
        posted.pending_transaction_id = "pending"
        added.append(posted)
    removed = [RemovedTransaction(account_id="plaid-account-1", transaction_id="pending")]
    plaid_service_mock = mocker.Mock()
    plaid_service_mock.sync_transactions.return_value = added, [], removed, "next"

    # Act
    PlaidImporter(DataImportRepository(), plaid_service_mock).import_transactions(session, account)

    # Assert
    session.expire_all()
    transactions = session.exec(select(Transaction)).all()
    credits = session.exec(select(CreditTransaction)).all()
    assert [tx.import_id for tx in transactions] == (["posted"] if added else [])
    assert [(ct.transaction_id, ct.amount) for ct in credits] == [(tx.id, expected_credit) for tx in transactions]
    plaid_account = session.get(PlaidAccount, 1)
    assert plaid_account is not None and plaid_account.cursor == "next"


def test_failed_transaction_is_retried_with_the_next_import(mocker, session: Session):
    # Arrange
    account = session.exec(select(Account)).one()
    session.add(Transaction(
        id=100, account_id=1, import_id="pending", date=datetime.date(2025, 1, 3), counterparty="c", description="d",
        amount_usd=1234, amount_eur=600, status=Transaction.Status.PENDING.value,
    ))
    session.commit()
    good = _create_plaid_tx("plaid-account-1", 1.00, "good", datetime.date(2025, 1, 2), False)
    bad = _create_plaid_tx("plaid-account-1", 12.34, "bad", datetime.date(2025, 1, 4), False)
    bad.pending_transaction_id = "pending"
    bad.counterparties = [{"name": "broken", "confidence_level": None}]
    removed = [RemovedTransaction(account_id="plaid-account-1", transaction_id="pending")]
    plaid_service_mock = mocker.Mock()
    plaid_service_mock.sync_transactions.return_value = [good, bad], [], removed, "next"
    under_test = PlaidImporter(DataImportRepository(), plaid_service_mock)
    notify = mocker.patch.object(under_test, "_send_notification", side_effect=Exception("Pushover unavailable"))

    def imported():
        session.expire_all()
        plaid_account = session.get(PlaidAccount, 1)
        assert plaid_account is not None
        amounts = {tx.import_id: tx.amount_eur for tx in session.exec(select(Transaction)).all()}
        return amounts, plaid_account.cursor

    # Act & Assert: the cursor and the pending transaction stay
    assert under_test.import_transactions(session, account) is False
    assert imported() == ({"good": None, "pending": 600}, "cursor-1")
    notify.assert_called_once()

    # Act & Assert: the retry imports the rest without duplicates
    bad.counterparties = []
    assert under_test.import_transactions(session, account) is True
    assert imported() == ({"good": None, "bad": 600}, "next")
    notify.assert_called_once()


def test_database_error_only_affects_its_own_transaction(mocker, session: Session):
    # Arrange
    account = session.exec(select(Account)).one()
    session.commit()
    bad = _create_plaid_tx("plaid-account-1", 1.00, "bad", datetime.date(2025, 1, 1), False)
    bad.name = None  # violates NOT NULL when flushed
    good = _create_plaid_tx("plaid-account-1", 2.00, "good", datetime.date(2025, 1, 2), False)
    plaid_service_mock = mocker.Mock()
    plaid_service_mock.sync_transactions.return_value = [bad, good], [], [], "next"
    under_test = PlaidImporter(DataImportRepository(), plaid_service_mock)
    mocker.patch.object(under_test, "_send_notification")

    # Act
    complete = under_test.import_transactions(session, account)

    # Assert
    assert complete is False
    assert [tx.import_id for tx in session.exec(select(Transaction)).all()] == ["good"]
