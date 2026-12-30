# Egyptian books write 1,234.50. Django's Arabic default swaps the two marks,
# so 1.5 sheets would read as "1,5" and 1.0000 as "1,0000".
DECIMAL_SEPARATOR = "."
THOUSAND_SEPARATOR = ","
NUMBER_GROUPING = 3
