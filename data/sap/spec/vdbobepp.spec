# table: VDBOBEPP
# desc: Business operation: entered / activated flow data (before it becomes VDBEPP)
# key: rbo
# index: bukrs ranl
RBO|CHAR|15|Business Operation Number (Loans)
BUKRS|CHAR|4|Company Code
RANL|CHAR|13|Contract Number
SVORGANG|CHAR|4|Business Operation (Activity)
DVORGANG|DATS|8|Activity date
SBEWART|CHAR|4|Flow Type
BBWHR|CURR|13|Amount in position currency
SBWHR|CUKY|5|Position Currency
DFAELL|DATS|8|Due date
SPLANIST|CHAR|1|Plan/actual indicator
