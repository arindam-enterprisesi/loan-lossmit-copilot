# table: ACDOCA
# desc: Universal journal (S/4HANA primary line items)
# key: rclnt rldnr rbukrs gjahr belnr docln
# index: kunnr | racct
RCLNT|CLNT|3|Client
RLDNR|CHAR|2|Ledger
RBUKRS|CHAR|4|Company Code
GJAHR|NUMC|4|Fiscal Year
BELNR|CHAR|10|Accounting Document Number
DOCLN|CHAR|6|Line item of the ledger document
RACCT|CHAR|10|G/L account
DRCRK|CHAR|1|Debit/credit indicator
HSL|CURR|23|Amount in company code currency
RHCUR|CUKY|5|Company code currency
BLART|CHAR|2|Document type
BUDAT|DATS|8|Posting date
KUNNR|CHAR|10|Customer number
