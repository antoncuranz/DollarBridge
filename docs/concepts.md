# Concepts and workflows

DollarBridge makes USD credit cards usable in an EUR budget. Each purchase is
booked in [Actual](https://actualbudget.org) with the EUR price it had on the day
of purchase. Once the statement is paid, the difference to the EUR actually spent
on the dollars is booked as "FX Fees and CCY Risk".

```
Plaid ──> transactions, credits, payments (USD) ──> Actual (EUR)
                 │                                     ▲
   EUR amounts ──┤ Mastercard rate / statement PDF     │
                 ▼                                     │
USD exchange ──> payment ──process──> FX cost per transaction
```

All amounts are integer cents. Rates are USD per EUR, so `EUR = USD / rate`.

## Terms

| Term | Meaning |
|---|---|
| Account | A credit card: Plaid account, Actual account, issuer, due day, autopay offset |
| Bank account | The USD account that pays the cards; only its balance is imported |
| Transaction | A purchase. `amount_eur` is its original EUR price, entered or confirmed by the user |
| Guessed amount | `amount_usd / Mastercard rate` of the purchase date; used while `amount_eur` is empty |
| Credit | A refund or statement credit. Applied to one or more transactions of the same card, it lowers their open USD amount |
| Payment | A card payment that settles one statement |
| Exchange | A EUR→USD conversion, entered by hand: `amount_eur = amount_usd / rate`, `fees_eur = paid_eur - amount_eur` |
| Neutral exchange | An exchange with `paid_eur = 0`: dollars that cost no EUR. It does not influence the rate of a payment |
| Cashback | A purchase paid with cashback: its EUR amount becomes 0 and a linked neutral exchange is created, which must cover one payment of the same card in full |
| Super user | Owns the exchanges, processes payments, and pays the cards of the other users |

Status: transactions go `PENDING → POSTED → PAID`, payments go
`PENDING → POSTED → PROCESSED`. A pending payment is a forecast.

## Monthly workflow

1. **Import** (`POST /api/import`, triggered from outside the app; one card via the
   UI). For each active card linked to Plaid:
   - Fetch changes since the last cursor. Positive amounts are transactions.
     Posted negative amounts are payments if the name matches a known text
     ("AUTOPAY PAYMENT", …), otherwise credits.
   - When a pending transaction posts, Plaid replaces it; its EUR amount and
     applied credits are kept.
   - Cache the Mastercard rates and export new posted transactions to Actual.
   - Once Plaid has updated after the statement closed, create a pending payment:
     posted transactions − credits of that statement, by posting date. Send a
     Pushover message.
   - If a transaction cannot be imported, send a message and keep the cursor, so the
     next import retries it. The payment forecast waits until the import is complete.
   - Finally, update bank balances and warn if payments due within 3 days exceed them.
2. **Set EUR amounts** by hand or from the statement PDF (**Statements**): an LLM
   finds the EUR amounts, the user reviews and saves them. Saving updates Actual.
3. **Apply credits** to transactions. The UI suggests a reduced EUR amount.
4. **Exchange** EUR to USD at an exchange service, enter it under **Exchanges** and assign it to
   payments. One exchange can cover several payments and vice versa. In Actual, split
   the bank transaction of the exchange into its amount and fee by hand.
5. **Match the payment.** The imported payment replaces the pending one if the
   amount is equal and the date is within 3 days. Otherwise it is added separately
   and a message is sent; the forecast can be deleted.
6. **Process** the payment once it is posted and fully covered. This calculates the
   FX cost, marks the transactions as paid and updates Actual. **Unprocess** (in the
   archive) reverts it.

## Calculation when processing

Transactions are taken oldest first (posting date) until they add up to the
payment. The sum must match exactly, every transaction needs an EUR amount and the
payment must be fully covered by exchanges. Neutral exchanges must equal the open USD
amount of the transactions with 0 EUR.

```
payment_eur = Σ assigned_usd / exchange.amount_usd × exchange.amount_eur   (without neutral)
rate        = (payment_usd − neutral_usd) / payment_eur
fx_cost(tx) = (tx_usd − applied credits) / rate − tx_eur                   (0 if tx_eur = 0)
```

The remaining difference to `payment_eur`, normally rounding, is added to the
transaction with the largest EUR amount. A negative FX cost is a gain.

Example: purchases of €100.00 ($110.00) and €50.00 ($54.00), paid with $164.00
exchanged at 1.08 for €153.50.

| | USD | EUR price | EUR at 1.08 | FX cost |
|---|---:|---:|---:|---:|
| Purchase 1 | 110.00 | 100.00 | 101.85 | +1.85 |
| Purchase 2 | 54.00 | 50.00 | 50.00 | 0.00 |
| Payment | 164.00 | 150.00 | 151.85 | +1.85 |

The exchange fee of €1.65 (153.50 − 151.85) is stored on the exchange. It is not
part of the FX cost and is not exported to Actual; it is booked with the manual split.

## Bookings in Actual

| | Super user | Other users |
|---|---|---|
| Transaction (posted) | `−(EUR + FX cost)`, split into EUR price and FX cost | `−EUR` in their own budget, no split |
| Payment (processed) | `+payment_eur` on the card account | `−payment_eur` on the super user's `actual_misc_account`, split into EUR prices and FX cost |

After processing, the super user's transactions and the payment add up to zero.
FX costs carry the date of the purchase, for other users the date of the payment.
Exchanges and credits are not booked. Changes made in Actual are not read back,
except that a category or payee set there is kept.

## Key figures (Exchanges page)

- **Still to exchange**: posted + pending transactions − unapplied credits −
  exchanged USD not yet used by a processed payment.
- **Virtual account**: EUR value of exchanged USD not needed for posted payments.
- **Average rate**: USD-weighted rate of the unpaid transactions not yet covered by
  exchanges. Exchanging above this rate yields an FX gain.

## Billing dates

`due_day`, `autopay_offset` and the issuer rules in
`backend/dates/business/issuer_rules.py` determine the statement and payment dates,
including weekend shifts.

## External services

Plaid (cards, balances), Mastercard (rates), Actual via
[actual-http-api](https://github.com/jhonderson/actual-http-api), the
OpenAI API (receives the full statement text), Pushover (messages).
oauth2-proxy provides the login. `scripts/amex_import.py` is independent: it
imports EUR card notifications from e-mails directly into Actual.
