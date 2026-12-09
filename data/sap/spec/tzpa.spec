# table: TZPA
# desc: Product types (Financial Assets Management), client level
# key: mandt gsart
# index: sanlf
MANDT|CLNT|3|Client
GSART|CHAR|3|Product Type
RANTYP|CHAR|1|Contract Type
SANLF|NUMC|3|Product Category
SKOGRP|NUMC|3|Condition Group
SFDLEV|CHAR|2|Not used
APLAN|NUMC|2|Cash management update period in years
SAKTPAS|CHAR|1|Indicator: Asset/Liability Transaction
AUSWA|CHAR|100|Field selection string
NUMKR|CHAR|2|Number range
JREFER|CHAR|1|Reference data indicator
JEINBEHALT|CHAR|1|Indicator for withholding of amount during disbursement
SEFFMETH|NUMC|1|Effective Interest Method
SZBMETH|CHAR|1|Interest Calculation Method
SDISEIN|CHAR|1|Type of Discount Withholding
PDISLIMIT|DEC|10|Discount limit accrued
SSOLIST|CHAR|1|Calculation using actual principle (or debit)
VVRANLWI1|NUMC|2|Secondary index description no. for class data
VVRANLWI2|NUMC|2|Secondary index description no. for class data
SZPA|CHAR|1|Interest per disbursement
SORDER|CHAR|1|Borrower's note via order management
SREVAL|CHAR|1|Determine price gain taking account of accruals/deferrals
DSART|CHAR|2|Planning type
SASGNCOMP|CHAR|1|Assign product type to TR-TM component
SREVALEXCL|CHAR|1|Price gains w/o proportionate gains from deferral write-back
SCOLLATER|CHAR|1|Collateral active
SREALEST|CHAR|1|Objects Active
SUSEREXIT|CHAR|1|User exit 14 active
DRAWNART|CHAR|3|Product Type of the Drawn Bond
DRAWNTEXT|CHAR|10|Additional Text for the Class of Drawn Positions
SPRODUCT|CHAR|1|Check Against Underlying Product
SFASTENTRY|CHAR|1|Creation Only Permitted Via Process Consumer Loan
SLIVEINS|CHAR|1|Credit Life Insurance Active
SDISBURSE|CHAR|1|Disbursement Permitted Only Via Loan
SDEFERRAL|CHAR|1|Deferral Active
SARREARCAP|CHAR|1|Capitalization of Overdue Items Active
SNOTICE|CHAR|1|Payoff for Consumer Loans Active
SNOTICE_LENDER|CHAR|1|Notice for Consumer Loans Active
SCAPITALTRANSFER|CHAR|1|Capital Transfer Active
SBODISBACTIVE|CHAR|1|Business Operation Disbursement Active
SAUTOPAYPP|CHAR|1|Automatic Payment Postprocessing Active
SEXTDUNING|CHAR|1|Extended Dunning Active
SRELEASE|CHAR|1|Start Release Only if Product Breached
SESCROW|CHAR|1|Escrow Active
SINSURANCE|CHAR|1|Indicator: Insurance Active for Product Type
SNO_CONDITIONS|CHAR|1|Do Not Create Conditions for This Product Type
CMS|CHAR|1|Link to CMS Relevant for Transaction Type
SIOA|CHAR|1|IOA Active
SLPG|CHAR|3|Limit Product Group
IC_PROD_TYPE|CHAR|1|Product Type Investor Contract
REFRATE|CHAR|1|Flag to activate/deactivate the multi-int. rate during disb.
RES_TIME_VALUE|NUMC|3|Residence Time Value
RES_TIME_UNIT|CHAR|6|Residence Time Unit
