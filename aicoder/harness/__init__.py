"""Harness — evidence about how a run ended, what it cost, and whether its
work can be delivered.

W2 adds the first two pieces:

  ``result``      RunResult / RunContext — one run's identity, structured
                  outcome and exactly-once terminal record
  ``completion``  the judge that turns evidence into that outcome

W4 adds the budget:

  ``budget``      RunBudget / BudgetTracker — what one run may consume
                  (model calls, tool calls, repairs, time) and the stall
                  rule; checked before it is spent, never after
"""
