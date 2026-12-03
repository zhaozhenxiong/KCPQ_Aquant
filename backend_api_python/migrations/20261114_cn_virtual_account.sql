ALTER TABLE qd_strategy_virtual_positions
    ADD COLUMN IF NOT EXISTS sellable_size DECIMAL(24,10) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_buy_date DATE;

UPDATE qd_strategy_virtual_positions
SET sellable_size = size
WHERE symbol_canonical ~ '^[0-9]{6}\.(SH|SZ|BJ)$'
  AND last_buy_date IS NULL
  AND sellable_size = 0;
