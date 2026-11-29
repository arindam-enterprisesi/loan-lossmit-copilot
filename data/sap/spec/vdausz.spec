# table: VDAUSZ
# desc: Drawings on a disbursement (payout instructions per payee)
# key: mandt bukrs ranl dtrans ttrans ntrans nverf
# index: partnr
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
RANL|CHAR|13|Contract Number
DTRANS|DATS|8|Flow data key: System date
TTRANS|TIMS|6|Transaction data key: system time
NTRANS|NUMC|4|Transaction data key: Consecutive number
NVERF|NUMC|2|Disposal number within an outpayment
RERF|CHAR|12|Entered by
DERF|DATS|8|First Entered on
TERF|TIMS|6|Time of Initial Entry
REHER|CHAR|10|Source of initial entry
RBEAR|CHAR|12|Employee ID
DBEAR|DATS|8|Last Edited on
TBEAR|TIMS|6|Last Edited at
RBHER|CHAR|10|Editing Source
SBEWART|CHAR|4|Flow Type
SANLF|NUMC|3|Product Category
NAME1|CHAR|35|Name 1
NAME2|CHAR|35|Name 2
NAME3|CHAR|35|Name 3
NAME4|CHAR|35|Name 4
PSTLZ|CHAR|10|Postal Code
ORT01|CHAR|35|City
LAND1|CHAR|3|Country Key
STRAS|CHAR|35|House number and street
PFACH|CHAR|10|PO Box
PSTL2|CHAR|10|P.O. Box Postal Code
PSKTO|CHAR|16|Account Number of Bank Account At Post Office
BANKN|CHAR|18|Bank account number
BANKL|CHAR|15|Bank number
BANKS|CHAR|3|Bank country key
STCD1|CHAR|16|Tax Number 1
STCD2|CHAR|11|Tax Number 2
STKZU|CHAR|1|Liable for VAT
STKZA|CHAR|1|Indicator: Business Partner Subject to Equalization Tax?
REGIO|CHAR|3|Region (State, Province, County)
BKONT|CHAR|2|Bank Control Key
DTAWS|CHAR|2|Instruction key for data medium exchange
DTAMS|CHAR|1|Report key for data medium exchange
XCPDK|CHAR|1|Indicator: Is the account a one-time account?
EMPFG|CHAR|16|Payee code
VCBTR|CURR|13|Drawing Amount from Disbursement
SCWHR|CUKY|5|Settlement Currency
BHWHR|CURR|13|Amount in local currency
ZLSCH|CHAR|1|Payment method
PARTNR|CHAR|10|Business Partner Number
SGTXT|CHAR|50|Item Text
BVTYP|CHAR|4|Partner bank type
SPRAS|LANG|1|Language Key
ANRED|CHAR|15|Title
DDISPO|DATS|8|Payment Date (Drawing)
BUKRS_REPLACE|CHAR|4|Company Code (replacement)
RANL_REPLACE|CHAR|13|Contract Number (replacement)
RBO|CHAR|15|Business Operation Number (Loans)
REMIT_INFO|CHAR|140|SEPA Payment Notes Information
IBAN|CHAR|34|IBAN (International Bank Account Number)
TRANSID|CHAR|35|SEPA Transaction ID
RETURNKEY|CHAR|6|CML SEPA return codes
RETURNRSN|CHAR|4|CML: SEPA Return Reasons
POREF|CHAR|26|SEPA Reference Field (Payment Engine)
PIREF|CHAR|26|SEPA Reference Field (Payment Engine)
