"""将每份 Nacos JSON 映射为统一连接字段，并保留不归平台管理的原字段。"""
from copy import deepcopy
import re

from app.shared.nacos_fields import DEFAULT_FIELDS, connection_values, merge, validate


def read(binding, force_refresh=False, client=None):
    from app.common.nacos import Nacos
    binding = validate(binding)
    result = (client or Nacos()).read_document(binding, force_refresh=force_refresh)
    return {'values': connection_values(binding, result['document']), 'md5': result['md5'],
            'document': deepcopy(result['document'])}


def publish(binding, values, expected_md5, client=None):
    from app.common.nacos import Nacos, NacosConflict
    binding = validate(binding)
    if not isinstance(expected_md5, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', expected_md5):
        raise ValueError('保存前请先读取 Nacos 配置，缺少有效版本。')
    client = client or Nacos()
    current = client.read_document(binding, force_refresh=True)
    if current['md5'] != expected_md5.lower():
        raise NacosConflict('Nacos 配置已被其他人修改，请重新读取后再保存。')
    document = merge(binding, current['document'], values)
    return client.publish_document(binding, document, expected_md5)
