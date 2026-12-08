"""PaySim fraud desk: unusual-activity analysis of the PaySim ledger.

A message goes through masking, an orchestrator, an extractor, and a responder.
The extractor only chooses a built-in question. Code fills every number afterwards.
The model does not receive ledger rows.
"""

__version__ = "0.3.0"
