"""Countersign's core: governed items, fingerprints, the sign-off ledger and signing.

Plain Python with no user interface code, so the command line (scripts/sign.py), the governance
check, the MCP server and the review app all call the same logic. Nothing in here prints or asks
for input; callers decide how to show results.
"""
