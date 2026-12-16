# table: VDGPO
# desc: Partner / role assignment to the loan (borrowers, co-borrowers, payee)
# key: mandt snumobj sobjekt partnr roletyp dtrans
# index: partnr | sobjekt
MANDT|CLNT|3|Client
SNUMOBJ|CHAR|2|Key for number range object
SOBJEKT|CHAR|13|Internal object key for the business partner table
PARTNR|CHAR|10|Business partner number
ROLETYP|CHAR|6|Business partner role
DTRANS|DATS|8|Flow data key: system date
DBEBEZ|DATS|8|Relationship start date
DENBEZ|DATS|8|Relationship end date
APPL|CHAR|4|Application category
ADR_REF|CHAR|10|Address ID
ROLE|CHAR|4|CML correspondence role type of recipient
PBEZ|DEC|10|Relationship percentage rate
BBEZ|CURR|13|Relationship amount
SBBEZ|CUKY|5|Currency key
KUNNR|CHAR|10|Customer number
GZLSCH|CHAR|1|Payment method for credit memos
BVTYP|CHAR|4|Partner bank type
ZLSCH|CHAR|1|Payment method
SDUNNDOC|CHAR|1|Dunning letter type
SDUNNBUC|CHAR|1|Post dunning charges and interest to this partner
NORDER|NUMC|8|Order number
MNDID|CHAR|35|Unique mandate reference per payment recipient
