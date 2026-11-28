# Demo Tech Gov KB

1. Python services use the standard library only unless an ADR approves a dependency.
2. Every public function has a unit test for its normal case and each documented error.
3. Invalid input raises `ValueError` with a message naming the field.
4. Money is never a float: amounts are integer minor units (satang).
