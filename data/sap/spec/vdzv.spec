# table: VDZV
# desc: Payment details of the loan (house bank, payment method, mandate)
# key: mandt bukrs rfha ssign waers dzverb sbewart
# index: sbewart | hbkid hktid
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
RFHA|CHAR|13|Contract Number
SSIGN|CHAR|1|Direction of flow
WAERS|CUKY|5|Currency Key
DZVERB|DATS|8|Payment details effective from
SBEWART|CHAR|4|Flow Type
CRUSER|CHAR|12|Entered by
DCRDAT|DATS|8|Entered On
TCRTIM|TIMS|6|Entry Time
UPUSER|CHAR|12|Last Changed by
DUPDAT|DATS|8|Changed on
TUPTIM|TIMS|6|Time changed
HBKID|CHAR|5|Short key for a house bank
HKTID|CHAR|5|ID for account details
RPZAHL|CHAR|10|Payer/payee
RPBANK|CHAR|4|Partner bank details
SZART|CHAR|1|Payment transaction
ZLSCH|CHAR|1|Payment method
UZAWE|CHAR|2|Payment method supplement
SPAYRQ|CHAR|1|Generate payment request
SPRSNG|CHAR|1|Individual payment
SPRGRD|CHAR|1|Determine grouping definition
SCSPAY|CHAR|1|Same direction necessary for joint payment?
ZWELS|CHAR|10|List of the Payment Methods to be Considered
MNDID|CHAR|35|Unique Reference to Mandate per Payment Recipient
