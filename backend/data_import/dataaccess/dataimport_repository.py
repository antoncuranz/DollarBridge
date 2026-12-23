import datetime
from typing import Optional, List

from sqlmodel import Session, col, select, func, true

from models import Account, Transaction, Credit, CreditTransaction, Payment, PlaidAccount, PlaidConnection
from models import User, BankAccount
from persistence import require_persisted_id


# how far an imported payment may be from the date predicted for the pending payment
PAYMENT_DATE_TOLERANCE_DAYS = 3


class DataImportRepository:
    def get_account(self, session: Session, user: User, account_id: int) -> Optional[Account]:
        stmt = select(Account).where((Account.user_id == user.id) & (Account.id == account_id))
        return session.exec(stmt).first()

    def get_all_accounts(self, session: Session) -> List[Account]:
        return list(session.exec(select(Account).where(col(Account.active).is_(True))).all())

    def get_all_bank_accounts(self, session: Session) -> List[BankAccount]:
        return list(session.exec(select(BankAccount)).all())

    def get_pending_payment(
        self, session: Session, account_id: int, due_date: datetime.date, amount_usd: int | None = None
    ) -> Optional[Payment]:
        if isinstance(due_date, str):  # some importers pass ISO strings
            due_date = datetime.date.fromisoformat(due_date)

        query = (col(Payment.account_id) == account_id) & (col(Payment.status) == Payment.Status.PENDING.value)

        if amount_usd is not None:
            # an imported payment: holidays can move it by a few days, the amount identifies it
            tolerance = datetime.timedelta(days=PAYMENT_DATE_TOLERANCE_DAYS)
            query = (
                query
                & (col(Payment.amount_usd) == amount_usd)
                & (col(Payment.date) >= due_date - tolerance)
                & (col(Payment.date) <= due_date + tolerance)
            )
        else:
            query = query & (col(Payment.date) == due_date)

        stmt = select(Payment).where(query)
        return session.exec(stmt).first()

    def create_pending_payment(
        self,
        session: Session,
        account: Account,
        statement_date: datetime.date,
        last_statement_date: datetime.date,
        due_date: datetime.date,
    ) -> Payment:
        account_id = require_persisted_id(account)
        # a statement contains what posted until its closing date; older rows only know the purchase date
        tx_date = func.coalesce(Transaction.posted_date, Transaction.date)
        credit_date = func.coalesce(Credit.posted_date, Credit.date)
        tx_sum = select(func.sum(Transaction.amount_usd)).where(
            (col(Transaction.account_id) == account_id)
            & (col(Transaction.status) == Transaction.Status.POSTED.value)
            & (tx_date <= statement_date)
            & (tx_date > last_statement_date)
        )
        credit_sum = select(func.sum(Credit.amount_usd)).where(
            (col(Credit.account_id) == account_id)
            & (credit_date <= statement_date)
            & (credit_date > last_statement_date)
        )
        amount_usd = (session.exec(tx_sum).first() or 0) - (session.exec(credit_sum).first() or 0)

        payment = Payment(
            account_id=account_id,
            date=due_date,
            counterparty=account.institution,
            description="Upcoming Payment",
            amount_usd=amount_usd,
            status=Payment.Status.PENDING.value,
        )
        session.add(payment)
        return payment

    def get_pending_payments_between(
        self, session: Session, bank_account_id: int, date_from: datetime.date, date_to: datetime.date
    ) -> List[Payment]:
        stmt = (
            select(Payment)
            .join(Account)
            .where(
                (Account.bank_account_id == bank_account_id)
                & (Payment.status == Payment.Status.PENDING.value)
                & (date_from <= Payment.date)
                & (Payment.date <= date_to)
            )
        )
        return list(session.exec(stmt).all())

    def get_payment_by_import_id(self, session: Session, import_id: str) -> Optional[Payment]:
        stmt = select(Payment).where(Payment.import_id == import_id)
        return session.exec(stmt).first()

    def get_credit_by_import_id(self, session: Session, import_id: str) -> Optional[Credit]:
        stmt = select(Credit).where(Credit.import_id == import_id)
        return session.exec(stmt).first()

    def get_transaction_by_import_id(self, session: Session, import_id: str) -> Optional[Transaction]:
        stmt = select(Transaction).where(Transaction.import_id == import_id)
        return session.exec(stmt).first()

    def get_or_create_payment(self, session: Session, import_id: str, args) -> tuple[Payment, bool]:
        model = self.get_payment_by_import_id(session, import_id)
        created = model is None
        if model is None:
            model = Payment(**args)
        session.add(model)

        return model, created

    def get_or_create_transaction(self, session: Session, import_id: str, args) -> tuple[Transaction, bool]:
        model = self.get_transaction_by_import_id(session, import_id)
        created = model is None
        if model is None:
            model = Transaction(**args)
        session.add(model)

        return model, created

    def move_credits(self, session: Session, source: Transaction, target: Transaction):
        """Moves applied credits to the transaction replacing the source, at most up to its amount."""
        session.flush()  # the target may not have an id yet
        target_id = require_persisted_id(target)
        remaining = target.amount_usd - sum(ct.amount for ct in target.credits)

        for ct in list(source.credits):
            amount = min(ct.amount, remaining)
            if amount > 0:
                session.add(CreditTransaction(credit_id=ct.credit_id, transaction_id=target_id, amount=amount))
                remaining -= amount
            session.delete(ct)

        session.flush()
        session.expire(source, ["credits"])
        session.expire(target, ["credits"])

    def get_or_create_credit(self, session: Session, import_id: str, args) -> tuple[Credit, bool]:
        model = self.get_credit_by_import_id(session, import_id)
        created = model is None
        if model is None:
            model = Credit(**args)
        session.add(model)

        return model, created

    def create_plaid_connection(
        self, session: Session, user: User, plaid_item_id: str, plaid_access_token: str
    ) -> PlaidConnection:
        user_id = require_persisted_id(user)
        connection = PlaidConnection(
            user_id=user_id, plaid_item_id=plaid_item_id, plaid_access_token=plaid_access_token
        )
        session.add(connection)
        return connection

    def get_plaid_connections(self, session: Session, user: User) -> List[PlaidConnection]:
        query = (PlaidConnection.user_id == user.id) if not user.super_user else true()
        stmt = select(PlaidConnection).where(query)
        return list(session.exec(stmt).all())

    def get_plaid_connection(self, session: Session, user: User, connection_id: int) -> Optional[PlaidConnection]:
        query = (PlaidConnection.user_id == user.id) if not user.super_user else true()
        stmt = select(PlaidConnection).where(query & (PlaidConnection.id == connection_id))
        return session.exec(stmt).first()

    def get_or_create_plaid_account(self, session: Session, plaid_account_id: str, args) -> tuple[PlaidAccount, bool]:
        stmt = select(PlaidAccount).where(PlaidAccount.plaid_account_id == plaid_account_id)
        model = session.exec(stmt).first()
        created = model is None
        if model is None:
            model = PlaidAccount(**args)
        session.add(model)

        return model, created

    def get_last_successful_update(self, session: Session, plaid_account_id: int) -> Optional[datetime.datetime]:
        stmt = select(PlaidAccount).where(PlaidAccount.id == plaid_account_id)
        account = session.exec(stmt).first()
        return account.last_successful_update if account is not None else None
