"""Pure local text helpers; not a Dot router or general execution tool system."""
from local_calculation import money_total
from local_time import clock_extraction


def local_response(prompt):
    # Parsers only accept their explicit, constrained input contracts. None
    # means the regular model handles it. A recognized but ambiguous clock
    # request instead returns an explicit clarification, never a guessed clock.
    return clock_extraction(prompt) or money_total(prompt)
