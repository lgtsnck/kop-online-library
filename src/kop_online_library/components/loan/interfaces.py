"""Публичные программные контракты компонента Loan."""

from typing import Protocol

from ...common.identifiers import CopyId, LoanId, UserId
from ...common.result import Result
from ...common.security import ActorContext
from .models import Loan, LoanFilters


CONTRACT_VERSION = "1.0.0"


class LoanService(Protocol):
    def issue_book(
        self, actor: ActorContext, reader_id: UserId, copy_id: CopyId
    ) -> Result[Loan]: ...

    def return_book(self, actor: ActorContext, loan_id: LoanId) -> Result[Loan]: ...


class LoanReader(Protocol):
    def get_loan(self, actor: ActorContext, loan_id: LoanId) -> Result[Loan]: ...

    def list_loans(
        self, actor: ActorContext, filters: LoanFilters
    ) -> Result[list[Loan]]: ...
