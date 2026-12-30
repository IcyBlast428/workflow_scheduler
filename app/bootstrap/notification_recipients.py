"""Resolve existing receiver lists without importing the scheduler."""
import re


def getReceiverList(receiver_str, send_type, connection) -> list:
    import pandas as pd
    cnname_list = []
    grpname_list = []
    individual_receiver_list = []
    group_receiver_list = []
    for match in re.finditer(r"(?P<cnname>[\u4e00-\u9fff]+)|(?P<grpname>[\w+]+)", receiver_str):
        if cnname := match.group("cnname"):
            cnname_list.append(cnname)
        if grpname := match.group("grpname"):
            grpname_list.append(grpname)
    if len(cnname_list) != 0:
        individual_formatted_clause = '\'' + '\',\''.join(cnname_list) + '\''
        individual_receiver_df = pd.read_sql_query(f"select {send_type} from immp_cfg_user_mail_sms where cnname in ({individual_formatted_clause});", connection)
        individual_receiver_list = individual_receiver_df[send_type].tolist()
    if len(grpname_list) != 0:
        group_formatted_clause = ' or '.join(["is_" + grpname + " = 1" for grpname in grpname_list])
        group_receiver_df = pd.read_sql_query(f"select {send_type} from immp_cfg_user_mail_sms where {group_formatted_clause};", con = connection)
        group_receiver_list = group_receiver_df[send_type].tolist()
    receiver_list = list(set(individual_receiver_list + group_receiver_list)) # list去重
    return receiver_list
