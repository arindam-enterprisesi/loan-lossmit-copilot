# table: VDBEPP
# desc: Planned flow records (planned items; interest / repayment schedule)
# key: mandt bukrs ranl dtrans ttrans ntrans
# index: ruzbel | rzebel | rdarnehm | rbo
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
RANL|CHAR|13|Contract Number
DTRANS|DATS|8|Flow data key: System date
TTRANS|TIMS|6|Transaction data key: system time
NTRANS|NUMC|4|Transaction data key: Consecutive number
RERF|CHAR|12|Entered by
DERF|DATS|8|First Entered on
TERF|TIMS|6|Time of Initial Entry
REHER|CHAR|10|Source of initial entry
RBEAR|CHAR|12|Employee ID
DBEAR|DATS|8|Last Edited on
TBEAR|TIMS|6|Last Edited at
RBHER|CHAR|10|Editing Source
DVORGANG|DATS|8|Activity date
SVORGANG|CHAR|4|Business Operation (Activity)
NVORGANG|CHAR|3|Activity number
SBEWART|CHAR|4|Flow Type
SREFBEW|CHAR|4|Reference flow type
SBEWZITI|CHAR|4|Flow category
SPLANIST|CHAR|1|Plan/actual record/record to be released indicator
SSOLHAB|CHAR|1|Debit/credit indicator
SSTORNO|CHAR|1|Reversal indicator
SSTOGRD|CHAR|2|Reason for Reversal
ZUONR|CHAR|18|Assignment number
RSTBLG|CHAR|10|Reverse Document Number
SGTXT|CHAR|50|Item Text
SANLF|NUMC|3|Product Category
DGUEL_KK|DATS|8|Date Condition Effective from
NLFD_ANG|NUMC|3|Offer consecutive number
SSTATI|NUMC|2|Status of data record
GSART|CHAR|3|Product Type
RREFKONT|CHAR|8|Account Assignment Reference in Financial Assets Management
GSBER|CHAR|4|Business Area
DORDER|DATS|8|Order day
NORDER|NUMC|8|Order Number
BNWHR|CURR|13|Nominal amount
SNWHR|CUKY|5|Currency of nominal amount
BBWHR|CURR|13|Amount in position currency
SBWHR|CUKY|5|Position Currency (Currency of Position Amount)
BCWHR|CURR|13|Settlement Amount
SCWHR|CUKY|5|Settlement Currency
BHWHR|CURR|13|Amount in local currency
KURS1|DEC|9|Exchange rate
KURS2|DEC|9|Exchange rate
DVALUT|DATS|8|Calculation Date
DFAELL|DATS|8|Due date/calculation date
DDISPO|DATS|8|Payment Date
DBESTAND|DATS|8|Position value date
DBERVON|DATS|8|Start of Calculation Period
DBERBIS|DATS|8|End of Calculation Period
ATAGE|NUMC|6|Number of days
ABASTAGE|NUMC|6|Number of base days in a calculation period
SZBMETH|CHAR|1|Interest Calculation Method
UMSKZ|CHAR|1|Special G/L Indicator
KOSTL|CHAR|10|Cost Center
SSPESEN|CHAR|1|Expenses key
RSOLL|CHAR|10|Account for debit posting
RHABEN|CHAR|10|Account for credit posting
RZKSOLL|CHAR|10|Debit interim account
RZKHABE|CHAR|10|Credit interim account
SBSLSOLL|CHAR|2|Posting Key
SBSLZKSO|CHAR|2|Posting Key
SBSLZKHA|CHAR|2|Posting Key
SHSLHABEN|CHAR|2|Posting Key
RBANKK|CHAR|10|Bank account
SFDLEV|CHAR|2|Planning Level
JFDUPD|CHAR|1|Record transferred to cash management and forecast
JONLAEN|CHAR|1|Indicator for fixing a flow record
JZINSBAS|CHAR|1|Flow in interest base
JZINSZPT|CHAR|1|Interest date
PKOND|DEC|10|Percentage rate for condition items
BBASIS|CURR|13|Calculation base amount
SSORTZIT|CHAR|1|Sort indicator for interest/repayment schedule calculations
SWOHER|CHAR|1|Source of flow record
SSTCKKZ|CHAR|1|Accrued interest method
SSTCKTG|CHAR|1|Accrued interest: Daily method
PEFFZINS|DEC|10|Effective Interest Rate
SEFFMETH|NUMC|1|Effective Interest Method (Financial Mathematics)
JVERF|CHAR|1|Indicator whether drawings exist for the disbursement
KUNNR|CHAR|10|Customer Number
BVTYP|CHAR|4|Partner bank type
ZLSCH|CHAR|1|Payment method
MABER|CHAR|2|Dunning Area
ZAHLS|CHAR|1|Block Key for Payment
RPARTNR|CHAR|10|Business Partner Number
SROLEXT|CHAR|3|Dummy function
RKLAMMER|CHAR|13|Classification Number for Finance Projects
JEINBEHALT|CHAR|1|Indicator for withholding of amount during disbursement
SZEGEN|NUMC|2|Generate incoming payment immediately
MWSKZ|CHAR|2|Tax on sales/purchases code
DTRANSREF|DATS|8|Flow data key: System date (reference)
TTRANSREF|TIMS|6|Transaction data key: system time (reference)
NTRANSREF|NUMC|4|Transaction data key: Consecutive number (reference)
RPNNR|CHAR|10|Daybook no.
HBKID|CHAR|5|Short key for a house bank
SBUST|NUMC|2|Posting control key
PWKURS|DEC|10|Security price for percentage quotation
DSTOCK|DATS|8|Premium reserve fund date
JVORAUS|CHAR|1|ID for planned record reference to an advance payment
AMMRHY|NUMC|3|Frequency in months
SKOART|NUMC|4|Condition Type (Smallest Subdivision of Condition Records)
SEXCLVON|NUMC|1|Exclusive Indicator for the Start of a Calculation Period
SULTVON|CHAR|1|Month-End Indicator for Start of a Calculation Period
SINCLBIS|NUMC|1|Inclusive Indicator for the End of a Calculation Period
SULTBIS|CHAR|1|Month-End Indicator for the End of a Calculation Period
SINCL|NUMC|1|Inclusive indicator for beginning and end of a period
DVERRECH|DATS|8|Settlement date
DPKOND|DATS|8|Determination date for percentage rate of condition items
RUMBLG|CHAR|10|Reference transfer document number
ZINKZ|CHAR|2|Exempted from Interest Calculation
SVULT|CHAR|1|Month-End Indicator for Value Date
JSOFVERR|CHAR|1|Immediate settlement
SINCLVERR|NUMC|1|Inclusive Indicator for Clearing Date
SULTVERR|CHAR|1|Month-End Indicator for Clearing Date
SREFZITI|CHAR|4|Refer.flow category in accrual/deferral flow records
STGBASIS|CHAR|1|Base Days Method
STGMETH|NUMC|1|Daily Method
SBASIS|CHAR|4|Calculation base reference
SBERFIMA|CHAR|4|Calculation category for cash flow calculator
SVORGKZ|NUMC|2|Activity indicator for debit/credit control
MANSP|CHAR|1|Dunning block
DGUEL_KP|DATS|8|Condition Item Valid From
NSTUFE|NUMC|2|Level number of condition item for recurring payments
DBPERIOD|DATS|8|Period start
SPAEXCL|NUMC|1|Exclusive Indicator for Start Date of a Period
SPAULT|CHAR|1|Month-End Indicator for Start Date of a Period
DEPERIOD|DATS|8|Period End
SPEINCL|NUMC|1|Inclusive Indicator for End Date of a Period
SPEULT|CHAR|1|Month-End Indicator for End of a Period
RKONT|NUMC|6|Quota number
DAUSZ|DATS|8|Lead date for withholding amounts for disbursement
SSOLIST|CHAR|1|Calculation using actual principle (or debit)
RDARNEHM|CHAR|10|Borrower/Applicant Number
BKOND|CURR|13|Condition item currency amount
RZEBEL|CHAR|10|Document number of waiver/write-off document
ZFBDT|DATS|8|Payment Date
DZFEST|DATS|8|Interest rate fixing date
SBERECH|CHAR|1|Grace Period Interest Method
BKARZINS|CURR|13|Int. for days betw. redemption clear. and pmnt (FiMa-internal)
BTITALK|CURR|13|Imputed annuity repayment amount (FiMa internal)
HDN_KUNNR|CHAR|10|Main Borrower Customer Number
SZART|CHAR|1|Payment transaction
RUZBEL|CHAR|10|Accounting Document Number
REBZJ|NUMC|4|Fiscal Year of the Relevant Invoice (for Credit Memo)
REBZG|CHAR|10|Number of the Invoice the Transaction Belongs to
REBZZ|NUMC|3|Line Item in the Relevant Invoice
S_SSDREF|CHAR|4|Reference flow category in borrower's note loan flow records
SAEND|NUMC|1|Change Indicator for FiMa Flow Records
XPORE|CHAR|1|Indicator: Individual Payment?
SPAYRQ|CHAR|1|Generate payment request
PRKEY|CHAR|10|Key Number for Payment Request
HKTID|CHAR|5|ID for account details
VORGTYP|CHAR|4|Activity Category (Posting Area)
ACENV|NUMC|4|Source in TR-LO posting area
SSIGN|CHAR|1|Direction of flow
SPRSNG|CHAR|1|Individual payment
UZAWE|CHAR|2|Payment method supplement
SPRGRD|CHAR|1|Determine grouping definition
SCSPAY|CHAR|1|Same direction necessary for joint payment?
ZWELS|CHAR|10|List of the Payment Methods to be Considered
PAYGR|CHAR|20|Grouping Field for Automatic Payments
JEXPOZINS|CHAR|1|Exponential Interest Calculation
SREVALEXCL|CHAR|1|Price gains w/o proportionate gains from deferral write-back
RBO|CHAR|15|Business Operation Number (Loans)
SROUND|CHAR|1|Rounding Category
SKALIDWT|CHAR|2|Interest Calendar
PPAYMENT|DEC|11|Payment Rate
AMMRHYZV|NUMC|2|Interest Settlement Frequency for Exponential Interest Calc.
LC_CAPITALS|CHAR|2|Effect of the Flow on Capital Amounts Status
LC_DISBURSE|CHAR|2|Effect of the Flow on the Disbursement Status
OP_APPLICATION|NUMC|2|Open Item Tool: Application Key
OP_RBO|CHAR|15|OI Tool: Locking Business Operation
DFAELL_OLD_EXT|DATS|8|Old Due Date
DDISPO_OLD_EXT|DATS|8|Old Payment Date
RBO_EXT|CHAR|15|Business Operation Number (Loans), external
SBEWEGRP2|NUMC|6|Flow Record Group in Cash Flow Calculator (Incoming Payment)
SUSP_REASON_TYPE|NUMC|3|Key for Overpayment Reason
MNDID|CHAR|35|Unique Reference to Mandate per Payment Recipient
REMIT_INFO|CHAR|140|SEPA Payment Notes Information
BROUNDUNIT|DEC|13|Rounding Unit for Amounts
SEPA_PD|DATS|8|Posting Date in the Document (SEPA direct debit)
