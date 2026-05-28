import requests
import os

# 从settings.py中获取Coze API配置
api_key = 'cdTlSf0fNOjY8eHXIGBM08PX2XHih24t8mni5AvUrma47xfrH'
base_url = 'https://api.coze.cn'

# 使用正确的请求头
headers = {
    'Authorization': f'Bearer {api_key}',
    'Content-Type': 'application/json',
    'Agw-Js-Conv': 'str'  # 官方要求的请求头
}

print("测试Coze API连接...")
print(f"API Key: {api_key[:10]}...")
print(f"Base URL: {base_url}")

# 使用正确的API路径
api_paths = [
    "/v1/datasets",  # 创建知识库的正确路径
    "/open_api/knowledge/document/create"  # 上传文档的正确路径
]

# 测试获取知识库列表
print("\n=== 测试获取知识库列表 ===")
try:
    url = f"{base_url}/v1/datasets"
    print(f"尝试获取知识库列表: {url}")
    response = requests.get(url, headers=headers, timeout=10)
    print(f"响应状态码: {response.status_code}")
    print(f"响应内容: {response.text[:500]}...")
    
    if response.status_code == 200:
        data = response.json()
        print(f"\n成功获取知识库列表，共 {len(data.get('data', []))} 个知识库")
    else:
        print(f"获取知识库列表失败: {response.status_code} - {response.text}")
except Exception as e:
    print(f"请求失败: {str(e)}")

# 测试创建知识库
print("\n=== 测试创建知识库 ===")
try:
    url = f"{base_url}/v1/datasets"
    print(f"尝试创建知识库: {url}")
    data = {
        "name": "测试知识库",
        "description": "用于测试的知识库",
        "format_type": 0  # 0=文本知识库
    }
    response = requests.post(url, headers=headers, json=data, timeout=10)
    print(f"创建知识库响应状态码: {response.status_code}")
    print(f"响应内容: {response.text[:500]}...")
    
    if response.status_code == 200:
        data = response.json()
        print(f"\n成功创建知识库，ID: {data.get('data', {}).get('id')}")
    else:
        print(f"创建知识库失败: {response.status_code} - {response.text}")
except Exception as e:
    print(f"测试创建知识库时出错: {str(e)}")

print("\n测试完成")

