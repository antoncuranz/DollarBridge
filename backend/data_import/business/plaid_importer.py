import traceback
from decimal import Decimal
from typing import Annotated

from fastapi import Depends
from sqlmodel import Session

from data_import.business.abstract_importer import AbstractImporter
from data_import.business.plaid_service import PlaidService
from data_import.dataaccess.dataimport_repository import DataImportRepository
from models import Transaction, Account, BankAccount


class PlaidImporter(AbstractImporter):
    def __init__(
        self, repository: Annotated[DataImportRepository, Depends()], plaid_service: Annotated[PlaidService, Depends()]
    ):
        super().__init__(repository)
        self.plaid_service = plaid_service

    def update_bank_account_balance(self, session: Session, bank_account: BankAccount):
        if bank_account.plaid_account is None:
            raise ValueError("Bank account is not linked to Plaid")
        balance = self.plaid_service.get_account_balance(bank_account.plaid_account)
        bank_account.balance = balance
        session.add(bank_account)

    def import_transactions(self, session: Session, account: Account) -> bool:
        plaid_account = account.plaid_account
        if plaid_account is None:
            raise ValueError("Account is not linked to Plaid")
        added, _, removed, next_cursor = self.plaid_service.sync_transactions(plaid_account)

        failed = []
        for tx in sorted(added, key=lambda tx: tx["date"]):
            try:
                # a savepoint, so that a failed transaction neither breaks the session nor leaves partial changes
                with session.begin_nested():
                    if tx["amount"] >= 0:
                        created_tx = self._process_transaction(session, account, tx)
                        if tx["pending_transaction_id"] is not None:
                            pending_tx = self.repository.get_transaction_by_import_id(
                                session, tx["pending_transaction_id"]
                            )
                            if pending_tx is not None:
                                created_tx.amount_eur = pending_tx.amount_eur
                                session.add(created_tx)
                                self.repository.move_credits(session, pending_tx, created_tx)

                    elif not tx["pending"]:
                        payment_strings = [
                            "AUTOPAY PAYMENT",
                            "AUTOPAY PYMT",
                            "MOBILE PAYMENT",
                            "MOBILE PYMT",
                            "PAYMENT THANK YOU",
                            "AUTOMATIC PAYMENT",
                        ]
                        if any(payment_string in tx["name"].upper() for payment_string in payment_strings):
                            self._process_payment(session, account, tx)
                        else:
                            self._process_credit(session, account, tx)
            except Exception:
                print("Error processing plaid transaction: " + self._print_tx(tx))
                traceback.print_exc()
                failed.append(tx)

        # a pending transaction holds the EUR amount and credits until its replacement is imported
        awaiting_replacement = {tx["pending_transaction_id"] for tx in failed}
        for tx in removed:
            if tx["transaction_id"] in awaiting_replacement:
                continue

            payment = self.repository.get_payment_by_import_id(session, tx["transaction_id"])
            if payment is not None:
                session.delete(payment)

            credit = self.repository.get_credit_by_import_id(session, tx["transaction_id"])
            if credit is not None:
                session.delete(credit)

            tx = self.repository.get_transaction_by_import_id(session, tx["transaction_id"])
            if tx is not None:
                session.delete(tx)

        if not failed:
            plaid_account.cursor = next_cursor
            session.add(plaid_account)
        session.commit()

        if failed:
            # the cursor stays, so the next import fetches the same changes again
            self._try_send_notification(
                "{} transactions of {} could not be imported. Retrying with the next import.".format(
                    len(failed), account.name
                )
            )
        return not failed

    def _posted_date(self, tx):
        # "date" is the posting date; "authorized_date" (the purchase) is what is shown
        return None if tx["pending"] else tx["date"]

    def _make_transaction_args(self, tx, account_id):
        counterparty = next((cp["name"] for cp in tx["counterparties"] if "HIGH" in cp["confidence_level"]), None)
        return {
            "account_id": account_id,
            "import_id": tx["transaction_id"],
            "date": tx["authorized_date"] or tx["date"],
            "counterparty": counterparty or tx["merchant_name"] or tx["name"],
            "description": tx["name"],
            "amount_usd": abs(int(Decimal(tx["amount"] * 100).quantize(1))),
            "status": Transaction.Status.PENDING.value if tx["pending"] else Transaction.Status.POSTED.value,
        }
