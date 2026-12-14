CREATE VIEW classified AS
SELECT rowid, *,
    CASE
        WHEN product_code IS NULL OR NOT product_code REGEXP '^[0-9]{5}[A-Z]{0,3}$' THEN 'other_code'
        WHEN unit_price <= 0 OR unit_price IS NULL THEN 'nonpositive_price'
        WHEN invoice REGEXP '^[0-9]+$' AND quantity > 0 THEN 'sale'
        WHEN invoice REGEXP '^C[0-9]+$' AND quantity < 0 THEN 'credit'
        ELSE 'other_invoice_or_quantity'
    END AS kind,
    CAST(ROUND(quantity * unit_price * 100) AS INTEGER) AS amount_pence,
    SUBSTR(invoice_date, 1, 7) AS month
FROM invoice_lines;

CREATE VIEW analysis_lines AS
SELECT * FROM classified
WHERE month BETWEEN '2010-12' AND '2011-11' AND kind IN ('sale', 'credit');

CREATE VIEW audit AS
SELECT CASE WHEN month IS NULL THEN 'missing_date'
            WHEN month BETWEEN '2010-12' AND '2011-11' THEN 'full_month'
            ELSE 'outside_full_months' END AS period,
       kind, COUNT(*) AS line_count,
       COUNT(*) - COUNT(customer_id) AS missing_customer_lines
FROM classified GROUP BY 1, 2;

CREATE VIEW monthly_sales AS
SELECT month,
       SUM(CASE WHEN kind = 'sale' THEN amount_pence ELSE 0 END) / 100.0 AS gross_gbp,
       -SUM(CASE WHEN kind = 'credit' THEN amount_pence ELSE 0 END) / 100.0 AS credit_gbp,
       SUM(amount_pence) / 100.0 AS net_gbp,
       COUNT(DISTINCT CASE WHEN kind = 'sale' THEN invoice END) AS sale_invoices,
       COUNT(DISTINCT CASE WHEN kind = 'sale' THEN customer_id END) AS known_buyers,
       SUM(CASE WHEN kind = 'sale' AND customer_id IS NULL THEN amount_pence ELSE 0 END) / 100.0 AS anonymous_gross_gbp
FROM analysis_lines GROUP BY month;

CREATE VIEW country_sales AS
SELECT country,
       SUM(CASE WHEN kind = 'sale' THEN amount_pence ELSE 0 END) / 100.0 AS gross_gbp,
       -SUM(CASE WHEN kind = 'credit' THEN amount_pence ELSE 0 END) / 100.0 AS credit_gbp,
       COUNT(DISTINCT CASE WHEN kind = 'sale' THEN invoice END) AS sale_invoices
FROM analysis_lines GROUP BY country;

CREATE VIEW customer_month AS
SELECT DISTINCT customer_id, month
FROM analysis_lines
WHERE kind = 'sale' AND customer_id IS NOT NULL;

CREATE VIEW retention AS
WITH cohorts AS (
    SELECT customer_id, MIN(month) AS cohort FROM customer_month GROUP BY customer_id
),
sizes AS (
    SELECT cohort, COUNT(*) AS cohort_size FROM cohorts GROUP BY cohort
),
months AS (
    SELECT DISTINCT month FROM monthly_sales
),
active AS (
    SELECT cohort, month, COUNT(*) AS active_buyers
    FROM cohorts JOIN customer_month USING (customer_id)
    GROUP BY cohort, month
)
SELECT sizes.cohort, months.month, sizes.cohort_size,
       12 * (CAST(SUBSTR(months.month, 1, 4) AS INTEGER) - CAST(SUBSTR(sizes.cohort, 1, 4) AS INTEGER))
          + CAST(SUBSTR(months.month, 6, 2) AS INTEGER) - CAST(SUBSTR(sizes.cohort, 6, 2) AS INTEGER) AS month_index,
       COALESCE(active.active_buyers, 0) AS active_buyers,
       1.0 * COALESCE(active.active_buyers, 0) / sizes.cohort_size AS retention_rate
FROM sizes JOIN months ON months.month >= sizes.cohort
LEFT JOIN active ON active.cohort = sizes.cohort AND active.month = months.month;

CREATE VIEW product_credits AS
WITH totals AS (
    SELECT product_code,
        SUM(CASE WHEN kind = 'sale' THEN amount_pence ELSE 0 END) AS gross,
        -SUM(CASE WHEN kind = 'credit' THEN amount_pence ELSE 0 END) AS credits,
        SUM(CASE WHEN kind = 'sale' THEN quantity ELSE 0 END) AS units_sold,
        -SUM(CASE WHEN kind = 'credit' THEN quantity ELSE 0 END) AS units_credited
    FROM analysis_lines GROUP BY product_code
),
labels AS (
    SELECT product_code, description,
        ROW_NUMBER() OVER (PARTITION BY product_code ORDER BY COUNT(*) DESC, description) AS rank
    FROM analysis_lines WHERE kind = 'sale' AND description IS NOT NULL
    GROUP BY product_code, description
)
SELECT totals.product_code, labels.description, gross / 100.0 AS gross_gbp,
       credits / 100.0 AS credit_gbp, units_sold, units_credited,
       1.0 * credits / gross AS credit_to_gross
FROM totals LEFT JOIN labels ON totals.product_code = labels.product_code AND labels.rank = 1
WHERE gross >= 100000 AND credits > 0;

CREATE VIEW duplicate_sensitivity AS
WITH numbered AS (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY invoice, product_code, description, quantity, invoice_date, unit_price, customer_id, country
        ORDER BY rowid
    ) AS copy
    FROM analysis_lines
)
SELECT COUNT(*) AS extra_rows, SUM(amount_pence) / 100.0 AS net_gbp_difference
FROM numbered WHERE copy > 1;
