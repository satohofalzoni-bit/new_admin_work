#!/usr/bin/env python3
"""
Coze API连接测试脚本
用于验证系统是否能够成功连接到Coze API
"""

import os
import sys

# 直接硬编码API配置
COZE_API_BASE_URL = 'https://api.coze.cn'
COZE_API_KEY = 'sat_pcdK8fBacjIwPEkUYdjZNiFt95COoAQHCdtwLirtReZq3vlG9tkw65SqLkEqhlTk'

# 直接创建CozeAPI实例，不依赖Django设置
class CozeAPI:
    def __init__(self):
        self.base_url = COZE_API_BASE_URL
        self.api_key = COZE_API_KEY
        # 正确的认证头
        self.headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
            'Agw-Js-Conv': 'str'  # 官方要求的请求头
        }
        print(f"Coze API初始化: Base URL={self.base_url}, API Key={self.api_key[:10]}...")
        # 检查API密钥格式
        if not (self.api_key.startswith('cz-') or self.api_key.startswith('pat_') or self.api_key.startswith('sat_')):
            print("警告: Coze API密钥格式不正确，应该以'cz-'、'pat-'或'sat-'开头")
    
    def create_knowledge_base(self, name, description=""):
        """创建Coze知识库"""
        import requests
        # 使用正确的API路径
        api_path = "/v1/datasets"
        url = f"{self.base_url}{api_path}"
        print(f"尝试创建知识库: {url}")
        # 注意：这里需要添加space_id参数，否则会失败
        # space_id可以从Coze开放平台获取，这里使用一个示例值
        # 实际使用时需要替换为真实的space_id
        data = {
            "name": name,
            "description": description,
            "space_id": "7623996340574109734",  # 用户提供的真实space_id
            "format_type": 0  # 0=文本知识库
        }
        
        try:
            response = requests.post(url, headers=self.headers, json=data, timeout=10)
            print(f"响应状态码: {response.status_code}")
            print(f"响应内容: {response.text[:500]}...")
            
            if response.status_code == 200:
                # 检查响应是否包含错误码
                try:
                    data = response.json()
                    if 'code' in data and data['code'] != 0:
                        print(f"Coze API错误: {data['msg']}")
                        return None
                    # 提取知识库ID
                    if 'data' in data:
                        # Coze API返回的是dataset_id而不是id
                        if 'dataset_id' in data['data']:
                            return {'dataset_id': data['data']['dataset_id']}
                        elif 'id' in data['data']:
                            return {'id': data['data']['id']}
                    return data
                except Exception as e:
                    print(f"解析响应失败: {str(e)}")
                    return None
            elif response.status_code == 401:
                print("Coze API认证失败，请检查API密钥是否正确")
                return None
            else:
                print(f"创建知识库失败: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"请求失败: {str(e)}")
        
        return None
    
    def get_knowledge_bases(self):
        """获取所有知识库"""
        import requests
        # 使用正确的API路径
        api_path = "/v1/datasets"
        url = f"{self.base_url}{api_path}"
        print(f"尝试获取知识库列表: {url}")
        
        try:
            response = requests.get(url, headers=self.headers, timeout=10)
            print(f"响应状态码: {response.status_code}")
            print(f"响应内容: {response.text[:500]}...")
            
            if response.status_code == 200:
                # 检查响应是否包含错误码
                try:
                    data = response.json()
                    if 'code' in data and data['code'] != 0:
                        print(f"Coze API错误: {data['msg']}")
                        return None
                    return data
                except Exception as e:
                    print(f"解析响应失败: {str(e)}")
                    return None
            elif response.status_code == 401:
                print("Coze API认证失败，请检查API密钥是否正确")
                return None
            else:
                print(f"获取知识库列表失败: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"请求失败: {str(e)}")
        
        return None

# 直接使用脚本中定义的CozeAPI类

def test_coze_connection():
    """测试Coze API连接"""
    print("=== Coze API连接测试 ===")
    
    try:
        # 初始化CozeAPI实例
        coze_api = CozeAPI()
        print("OK CozeAPI实例初始化成功")
        
        # 测试获取知识库列表
        print("\n测试获取知识库列表...")
        knowledge_bases = coze_api.get_knowledge_bases()
        
        if knowledge_bases:
            print("OK 获取知识库列表成功")
            if 'data' in knowledge_bases:
                print(f"  找到 {len(knowledge_bases['data'])} 个知识库")
                for i, kb in enumerate(knowledge_bases['data'], 1):
                    print(f"  {i}. {kb.get('name')} (ID: {kb.get('id')})")
        else:
            print("ERROR 获取知识库列表失败")
        
        # 测试创建知识库
        print("\n测试创建知识库...")
        test_kb_name = "测试知识库"
        test_kb = coze_api.create_knowledge_base(test_kb_name, "测试用知识库")
        
        if test_kb:
            # 检查返回的是dataset_id还是id
            kb_id = test_kb.get('dataset_id') or test_kb.get('id')
            print(f"OK 创建知识库成功: {test_kb_name} (ID: {kb_id})")
        else:
            print("ERROR 创建知识库失败")
        
        print("\n=== 测试完成 ===")
        print("如果所有测试都通过，说明系统已成功与Coze建立连接")
        print("如果测试失败，请检查API密钥权限和网络连接")
        
    except Exception as e:
        print(f"ERROR 测试过程中出现错误: {str(e)}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    test_coze_connection()

def test_coze_connection_2():
    """测试Coze API连接"""
    print("=== Coze API连接测试 ===")
    
    try:
        # 初始化CozeAPI实例
        coze_api = CozeAPI()
        print("OK CozeAPI实例初始化成功")
        
        # 测试获取知识库列表
        print("\n测试获取知识库列表...")
        knowledge_bases = coze_api.get_knowledge_bases()