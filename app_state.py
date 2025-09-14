from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Any, TYPE_CHECKING, List

# Avoid runtime import cycle by using forward reference string for type hints
if TYPE_CHECKING:
    from infocar import InfoCarSession
    from config_manager import AppConfig


@dataclass
class CheckingAccount:
    email: str
    password: str
    session: Optional["InfoCarSession"] = None


@dataclass
class Stats:
    all_checks: int = 0
    earliest_ever_time: Optional[datetime] = None
    current_earliest_time: Optional[datetime] = None
    last_found_time: Optional[datetime] = None


@dataclass
class AppState:
    session: Optional["InfoCarSession"] = None
    stats: Stats = field(default_factory=Stats)

    # Optional convenience holders
    reservation: Optional[dict[str, Any]] = None
    cfg: Optional["AppConfig"] = None
    started_checking_at: Optional[datetime] = None

    # List of additional accounts to use for exam checking (round-robin)
    checking_accounts: List[CheckingAccount] = field(default_factory=list)
