# table: VDARL
# desc: Loans (loan header / contract master). One row is one loan contract.
# key: mandt bukrs sarchiv ranl
# index: rdarnehm | hdn_kunnr | sanlf gsart
MANDT|CLNT|3|Client
BUKRS|CHAR|4|Company Code
SARCHIV|CHAR|1|Archiving Category Indicator
RANL|CHAR|13|Contract Number
RERF|CHAR|12|Entered by
DERF|DATS|8|First Entered on
TERF|TIMS|6|Time of Initial Entry
REHER|CHAR|10|Source of initial entry
RBEAR|CHAR|12|Employee ID
DBEAR|DATS|8|Last Edited on
TBEAR|TIMS|6|Last Edited at
RBHER|CHAR|10|Editing Source
SOBJEKT|CHAR|10|Internal key for object
SSTATI|NUMC|2|Status of data record
SANLF|NUMC|3|Product Category
GSART|CHAR|3|Product Type
RREFKONT|CHAR|8|Account Assignment Reference in Financial Assets Management
HBKID|CHAR|5|Short key for a house bank
HKTID|CHAR|5|ID for account details
STITEL|NUMC|3|Loan Type Indicator
SGLZB|CHAR|4|SCB asset group indicator
SFIBG|NUMC|4|Asset Grouping Indicator
SBILK|CHAR|2|Balance Sheet Indicator
XALKZ|CHAR|15|Short name
XALLB|CHAR|60|Long name
XAKT|CHAR|32|File Number
RANLALT1|CHAR|13|Alternative Identification
RANLALT2|CHAR|13|Alternative identification 2
SGR1|CHAR|6|Group Key 1 (Freely Available)
SGR2|CHAR|6|Group Key 2 (Freely Available)
RKLAMMER|CHAR|13|Classification Number for Finance Projects
RANLKET|CHAR|13|Principle loan investment number
RANTRAG|CHAR|13|Application number
SSOLIST|CHAR|1|Plan/Actual principle
SFRIST|NUMC|2|Loan Term
BANTRAG|CURR|13|Capital applied for
SANTWHR|CUKY|5|Currency
DANTRAG|DATS|8|Entry Date of Loan Application
BZUSAGE|CURR|13|Commitment capital
DZUSAGE|DATS|8|Loan - Date of Commitment by Lender
DZUSAGE_ORIGIN|DATS|8|Date of the Original Approval from the Lender
DBLFZ|DATS|8|Start of Term
DELFZ|DATS|8|End of Loan Term
DBDIS|DATS|8|Start of distribution of discount
SDISMETH|NUMC|1|Discount distribution method
SSICHER|CHAR|4|Primary collateral
SVZWECK|CHAR|2|Purpose of Loan
SSONDER|NUMC|2|Special treatment of loan
SFIWO|CHAR|2|Indicator: Type of Residential Object Financing
SDTI|NUMC|5|DTI indicator
SHOME|NUMC|3|Home statement
SLAENDER|CHAR|3|Country ID
AABTRET|NUMC|2|Number of Assignments Still Possible
BABTRET|CURR|13|Minimum amount for assignments
SNICHTAB|NUMC|2|Reason for Non-Acceptance
DARCHIV|DATS|8|Date of Rejection/Withdrawal
BGESDAR|CURR|13|Total amount of syndicated loan
DKONS|DATS|8|Syndicate loan date
SKWGKRED|NUMC|1|Credit category indicator Para. 75 report (Austria)
SKWGDAR|NUMC|1|Credit type indicator for Austrian reporting
JORIG|NUMC|1|Posting system indicator for borrower's note loans
VVSLOEKZ|NUMC|1|Deletion indicator
SDTYP|NUMC|3|Loans Class
DBEWI|DATS|8|Approval date
SABTRANS|CHAR|1|Indicator for Possible Foreign Assignment
AKONS|NUMC|3|Number of syndicate members
SFGKZ|CHAR|1|Release Indicator
SABT|CHAR|4|Assignee
MABER|CHAR|2|Dunning Area
MAHNS|NUMC|1|Dunning Level
MADAT|DATS|8|Date of Last Dunning Notice
RPNR|NUMC|8|Activity number/rollover number
RSBEAR|CHAR|12|Dummy field 12 characters CHAR
SONDST|CHAR|2|Special posting treatment
SGRP3|CHAR|6|Group Key 3 (Freely Available)
SGRP4|CHAR|6|Group Key 4 (Freely Available)
SZKEY|NUMC|2|Indicator for Control of Incoming Payment Distribution
BEGRU|CHAR|4|Authorization Group
SVERFU|NUMC|2|Type of Restraint on Drawing
STITART|NUMC|2|Borrower's Note Loan Security Type
NABTRV|CHAR|15|Contract of assignment number
NAVAL|CHAR|15|Guarantee number
DABTR|DATS|8|Date of assignment
DVERFU|DATS|8|Date of restraint on disposal upto
SFGBEW|NUMC|2|Transaction data to be released available
DELSOZ|DATS|8|Date of last special interest payment period
RPORTB|CHAR|10|Portfolio
SREGION|CHAR|4|Sales Region
SGESST|CHAR|4|Branch Office
SBEA|NUMC|2|Loan Processing Indicator
SOBEZ|CHAR|2|Organizational District
SBEZIRK|CHAR|4|Agent District
SPLIT|CHAR|1|Debit position splitting
BNBUERG|CURR|13|Initial capital not guaranteed
SREFZINS|CHAR|1|Loan With Reference Interest Rate
SMAHNM|CHAR|1|Loan Manual Dunning Level
SIHERK|CHAR|2|Version Number Component
RGENUM|CHAR|10|Character Field Length = 10
DRUECK|DATS|8|Date when loan will probably be redeemed
SABGRENZ|CHAR|1|Loan Discount Accrual/Deferral Method
SFEST|CHAR|1|Indicator for Control of Fixed Contract
SRATING|CHAR|3|Rating
SRATAGEN|CHAR|10|Rating agency
RDARNEHM|CHAR|10|Business Partner Number
OBJNR|CHAR|22|Object Number for Financial Transactions
HDN_KUNNR|CHAR|10|Main Borrower Customer Number
SKWG14_NEU|CHAR|2|Position grouping acc. Para 14 GBA (Sec. and loans)
RANLSTAMNR|CHAR|13|Master number part of loan number for finding contracts
MIGDATE|DATS|8|Migration date
SDUNNCMP|CHAR|2|Summarization Level for Dunning Letter
XNODUNN|CHAR|1|Exclude Loan from Dunning Run
ZUOND|CHAR|18|Assignment
REFER|CHAR|16|Internal Reference
MERKM|CHAR|25|Characteristics
SDUNCHARG|CHAR|1|Post Dunning Charges and Interest to this Contract
SWHRORG|CUKY|5|Loan currency before conversion to EURO
DCONVERT|DATS|8|Date loan was converted to EURO
DCORRECT|DATS|8|Date for adjustment flows resulting from EURO conversion
SAKTPAS|CHAR|1|Indicator: Asset/Liability Transaction
RPZAHL|CHAR|10|Payer/payee
GSBER|CHAR|4|Business Area
JNOREPAY|CHAR|1|Payoff Lock
JNODOIP|CHAR|1|Blocked by Payoff: No Open Item Clearing for Loan
COM_VAL_CLASS|NUMC|4|General Valuation Class
SARC_EXCL|CHAR|1|Documents For The Loan May Not Be Archived
SARC_DOCS|CHAR|1|Indicator: Archived Loan Documents Exist
NO_PLAN_DONE|CHAR|1|Do Not Transfer Loan to Status 'Completed'
DPLAN_SET|DATS|8|Date of Transfer of Contract into Status Planned Completed
DOPEN|DATS|8|Opening Date of a Loan Contract
DCLOSE|DATS|8|Closing Date of a Loan Contract
DUNN_BLOCK_TILL|DATS|8|Expiration Date of Dunning Lock
XNOIOA|CHAR|1|Lock for Interest on Arrears
NOIOA_TILL|DATS|8|Expiry Date of Lock on Interest on Arrears
ORIGIN|CHAR|2|Loan Origin
DCALLEND|DATS|8|Provision Expiry Date
SVER_EXCL|CHAR|1|Documents for the loan may not be summarized
LC_DISBURSEMENT|CHAR|1|Processing Characteristic: Disbursement Status
LC_CAPITALS|CHAR|1|Processing Characteristic: Status of Capital Amounts
LC_PLANNED_FLOW|CHAR|1|Processing Characteristic: Status of Planned Records
LC_DEBIT|CHAR|1|Processing Characteristic: Status of Customer Receivables
LC_CREDIT|CHAR|1|Processing Characteristic: Status of Customer Payables
LC_STATUS|CHAR|1|Status of Processing Characteristics for Loan
PAYM_STATUS|CHAR|1|Payment Status
STOP_INDICATOR|CHAR|1|Stop Indicator
PRODUCT_ID|CHAR|18|Internal Product ID
PRODUCT_VERSION|NUMC|4|Product Version
SCHUFA_MESSAGE|CHAR|1|Business Partner Has Signed a Schufa Declaration
DAT_FULL_PAY|DATS|8|Date of Full Disbursement
DAT_OF_CANCEL|DATS|8|Rescission Date
FLG_CNCL|CHAR|1|Rescission Indicator
DINSTR|DATS|8|Date Customer Was Instructed About Rescission Rights
ORGUNIT|CHAR|12|Organizational Unit
DISTRIB_CHANNEL|CHAR|10|Sales Channel
FLG_CNCL_CLI|CHAR|1|Indicator: Rescind Credit Life Insurance
FLG_NO_CHANGE|CHAR|1|Only Limited Changes Possible for Contract Indicator
SCHEME_ID|CHAR|3|Calculation Profile for Interest on Arrears Calculation
SSTATE_OF_EXEC|CHAR|3|Region Where Contract Concluded
WAIVE_REASON|CHAR|3|Reason for Automatic Waiver of Charges
WAIVE_METHOD|NUMC|1|Waiver Method
BACKOFFICE_ID|NUMC|8|Back Office
FLG_NON_ACCRUAL|CHAR|1|Non-Accrual Status Permitted
SFIMA_METHOD|CHAR|1|Control Settings for FiMa Connection
GRACE_DAYS|NUMC|3|Grace Days
NOIOA_TILL_BLOCK|DATS|8|End Date of Non-IOA Period
RP_RELEVANT|CHAR|1|Indicator: 'CLC-Relevant' (Consumer Line of Credit)
CONTRACT_BIC|CHAR|11|SWIFT/BIC for International Payments
CONTRACT_IBAN|CHAR|34|IBAN (International Bank Account Number)
IBAN_DET|CHAR|1|IBAN Determination Type for Contract
VDBEPP_DBEAR|DATS|8|Planned Records Last Edited On
VDBEPP_TBEAR|TIMS|6|Planned Records Last Edited At
VDBEPP_RBHER|CHAR|10|Planned Records Editing Source
