# table: BSEG
# desc: FI document line items
# key: mandt bukrs belnr gjahr buzei
# index: kunnr | zuonr
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
BELNR|CHAR|10|Accounting Document Number
GJAHR|NUMC|4|Fiscal Year
BUZEI|NUMC|3|Line item number
BSCHL|CHAR|2|Posting key
KOART|CHAR|1|Account type
SHKZG|CHAR|1|Debit/credit indicator
DMBTR|CURR|13|Amount in local currency
WRBTR|CURR|13|Amount in document currency
HKONT|CHAR|10|General ledger account
KUNNR|CHAR|10|Customer number
AUGBL|CHAR|10|Clearing document number
AUGDT|DATS|8|Clearing date
ZUONR|CHAR|18|Assignment number
SGTXT|CHAR|50|Item text
