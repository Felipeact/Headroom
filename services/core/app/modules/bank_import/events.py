"""Events the bank_import module publishes (spec 17c, door 5)."""

# After a statement import is saved or a saved one is deleted. Payload: `import_id` (str),
# `added` and `removed` (int, the transaction counts the change put in or took out).
STATEMENTS_IMPORTED = "statements.imported"
