# table: VZZKOKO
# desc: Condition header (offer / contract terms, term, commitment, notice, effective interest)
# key: mandt bukrs sanlf rkey1 dguel_kk nlfd_ang
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
SANLF|NUMC|3|Product Category
RKEY1|CHAR|13|Key part 1
DGUEL_KK|DATS|8|Date Condition Effective from
NLFD_ANG|NUMC|3|Offer consecutive number
SSTATI|NUMC|2|Status of data record
SKOKOART|NUMC|2|Type of Condition Header
STILGRHY|NUMC|2|Payment cycle
STILGART|NUMC|1|Repayment Type Indicator
SDISEIN|CHAR|1|Type of Discount Withholding
KZAHLUNG|DEC|10|Pay-in/disbursement rate
BZAHLUNG|CURR|13|Pay-in/disbursement amount
SWHRZHLG|CUKY|5|Currency of payment amount
BZUSAGE|CURR|13|Commitment capital
SWHRZUSA|CUKY|5|Currency of commitment amount
PEFFZINS|DEC|10|Effective Interest Rate
SEFFMETH|NUMC|1|Effective Interest Method (Financial Mathematics)
SZBMETH|CHAR|1|Interest Calculation Method
SDISKO|CHAR|1|Discounted
DKUEND|DATS|8|Date of notice
SKUEND|NUMC|3|Reason for Notice
DKUENDDG|DATS|8|Earliest Possible Date for Notice Given by the Lender
DBLFZ|DATS|8|Start of Term
DBLFZ_ORIGIN|DATS|8|Original Term Start
DELFZ|DATS|8|End of Term
DRESAM|DATS|8|Reservation of Conditions On
DRESBIS|DATS|8|Reservation of Conditions Until
DANGAM|DATS|8|Offer creation date
DANGBIS|DATS|8|Offer Effective To
SANGVOR|NUMC|2|Offer/Acceptance Reservation Indicator
JANNAHME|CHAR|1|Offer Acceptance Indicator
SANNAHME|NUMC|2|Type of offer acceptance indicator
DANNAHME|DATS|8|Date of acceptance of offer
JVERTRAG|CHAR|1|Indicator: Contract Created?
DVERTRAM|DATS|8|Contract creation date
DVERTBIS|DATS|8|Return contract by
PMANEFFZ|DEC|10|Internal Effective Interest Rate
SEFFM2|NUMC|1|Effective Interest Method (Financial Mathematics)
SKUEGL|NUMC|3|Notice Arrangement Lender
RPNR|NUMC|8|Activity number/rollover number
DEFSZ|DATS|8|Date of fixed period end
DGES|DATS|8|Earliest Notice Date in acc. with the Legal Right of Notice
SGESAUS|CHAR|1|Legal Right of Notice Excluded
SZKZ|CHAR|1|Special int. ID for int. on arrears for remaining balance
NANGEBOT|NUMC|3|Offer consecutive number
SINCL|NUMC|1|Inclusive indicator for beginning and end of a period
ZVRHYEFF|NUMC|3|Int.sttlmnt frequency for effective int.rate calc.in months
PVGLEFFZ|DEC|10|Comparative Effective Interest
SULTEFSZ|CHAR|1|Month-end indicator for end of fixed period
DABEFFZ|DATS|8|Date when calculation of effective rate starts
DKUENDDN|DATS|8|Earliest Possible Date for Notice Given by the Borrower
SKUEDN|NUMC|3|Notice Arrangement Borrower
SKUEART|NUMC|3|Notice Type for the Loan
DMARKTZINS|DATS|8|ISB: Market Rate Date: Market Interest Rate for NPV Calc.
SKALIDWT|CHAR|2|Interest Calendar
EDEFFZINS|DEC|10|Relevant for Closely Defined Effective Interest
EDEFFMETH|CHAR|1|Effective Interest Method - Acc. to EU Gdline Int.Statistics
JAHREFFZINS|DEC|10|Relevant for Yearly Eff. Interest Acc Guideline 87/102/EU
JAHREFFMETH|CHAR|1|Effective Interest Method - Acc. to EU Gdline Int.Statistics
PEFFZINS_ORIGIN|DEC|10|Original Effective Interest Rate
ORIGINAL_TERM|NUMC|3|Original Term in Months
OVERALL_RUNTIME|NUMC|3|Overall Term
ORIG_CREDIT_SUM|CURR|13|Original Total Loan Amount
DATE_REPAYMENT|DATS|8|Start Date for Repayment
DATE_FIRST_RATE|DATS|8|Due Date for First Installment to Include a Repayment Amount
DAY_OF_PAYMENT|NUMC|2|Day of Installment Payment
CLEARING_RATE|CURR|13|Amount for Final Loan Installment Payment
EFF_INT_L_PYMNP|DEC|10|Effective Interest Rate for Last Change to Installment Plan
DEFF_INT_L_PYMNP|DATS|8|Key Date for Last Change to Installment Plan
REPAY_DELAY|NUMC|2|Model Calculation: DE for Periods of Repayment Suspension
CALCULATED_PARAM|CHAR|4|Calculate Installment Amount or Number of Installments?
CURR_CREDIT_SUM|CURR|13|Current Total Loan Amount
BROUNDUNIT|DEC|13|Rounding Unit for Amounts
SROUND|CHAR|1|Rounding Category (Round up, Round Down or Number Rounding)
BOVERLIMIT|CURR|13|Drawing Tolerance as Amount
POVERLIMIT|DEC|10|Drawing Tolerance as a Percentage
CONTAB|CHAR|8|Condition Table
CONTAB_VERSION|NUMC|4|Version Number for a Condition Table
TERM_PAYMENT|CHAR|1|Category of Last Installment
PAPR_ORIGIN|DEC|10|Original U.S. Effective Interest Rate
