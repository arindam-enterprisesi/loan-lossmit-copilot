# table: VDBEKI
# desc: Actual flow: document header (posted loan documents)
# key: mandt bukrs rbelkpfd
# index: bukrs ranl | rvzblg | ruzbel | rzebel
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
RBELKPFD|CHAR|10|Document Number of Document Header (Loan)
SANLF|NUMC|3|Product Category
RANL|CHAR|13|Contract Number
DGUEL_KK|DATS|8|Date Condition Effective from
NLFD_ANG|NUMC|3|Offer consecutive number
RKLAMMER|CHAR|13|Classification Number for Finance Projects
DVORGANG|DATS|8|Activity date
SVORGANG|CHAR|4|Business Operation (Activity)
NVORGANG|CHAR|3|Activity number
SSTATI|NUMC|2|Status of data record
RREFKONT|CHAR|8|Account Assignment Reference in Financial Assets Management
HKONT|CHAR|10|General Ledger Account
GSBER|CHAR|4|Business Area
SBLART|CHAR|2|Document type
DBLDAT|DATS|8|Document Date in Document
DBUDAT|DATS|8|Posting Date in the Document
DGJAHR|NUMC|4|Fiscal Year
DMONAT|NUMC|2|Fiscal period
SSTORNO|CHAR|1|Reversal indicator
SSTOGRD|CHAR|2|Reason for Reversal
ZUONR|CHAR|18|Assignment number
RSTBLG|CHAR|10|Reverse Document Number
RZEBEL|CHAR|10|Doc.no. of debit pos. doc.header (only for inc.pmnt records)
DORDER|DATS|8|Order day
DANJRNL|DATS|8|Date of transferal to journal
DANFIBU|DATS|8|Date of transferal to FiAc
UANFIBU|TIMS|6|Time of transfer to financial accounting
SSPESEN|CHAR|1|Expenses key
NORDER|NUMC|8|Order Number
RBANKK|CHAR|10|Bank account
SSTCKKZ|CHAR|1|Accrued interest method
SSTCKTG|CHAR|1|Accrued interest: Daily method
PEFFZINS|DEC|10|Effective Interest Rate
SEFFMETH|NUMC|1|Effective Interest Method (Financial Mathematics)
RERF|CHAR|12|Entered by
DERF|DATS|8|First Entered on
TERF|TIMS|6|Time of Initial Entry
REHER|CHAR|10|Source of initial entry
DSTOCK|DATS|8|Premium reserve fund date
RPNNR|CHAR|10|Daybook no.
RVZBLG|CHAR|10|Accounting Document Number
RPNSUP|CHAR|10|Super prima nota for grouping in autom.deb.pos.
RUMBLG|CHAR|10|Reference transfer document number
SEVALPOST|CHAR|1|PEC for flow executed indicator yes/no
RUZBEL|CHAR|10|Accounting Document Number
ACENV|NUMC|4|Source in TR-LO posting area
S_COMPR|CHAR|1|Summarization indicator for summarization of loan doc. data
