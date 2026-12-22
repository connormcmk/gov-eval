"""Seats. A seat is anything with act(observation) -> {"actions": [...]}.

The game does not care what is behind a seat: a rule, a model called through
any provider, or a process someone else runs and pays for. See base.Seat for
the contract and README.md for the wire format.
"""
from .base import Seat, world_of  # noqa: F401
