import requests
import os

api_key = 'cdTlSf0fNOjY8eHXIGBM08PX2XHih24t8mni5AvUrma47xfrH'
base_url = 'https://api.coze.cn'

# 测试不同的认证方式
auth_methods = [
    ('Bearer', {'Authorization': f'Bearer {api_key}'}),
    ('x-api-key', {'x-api-key': api_key}),
    ('both', {'Authorization': f'Bearer {api_key}', 'x-api-key': api_key})
]

# 测试不同的API路径
api_paths = [
    "/api/knowledge_bases",
    "/v1/knowledge_bases",
    "/open_api/v1/knowledge_bases",
    "/knowledge_bases"
]

print("详细测试Coze API连接...")
print(f"API Key: {api_key[:10]}...")
print(f"Base URL: {base_url}")

# 测试获取知识库列表
print("\n=== 测试获取知识库列表 ===")
for auth_name, headers in auth_methods:
    print(f"\n使用{auth_name}认证:")
    for api_path in api_paths:
        try:
            url = f"{base_url}{api_path}"
            print(f"  尝试: {url}")
            response = requests.get(url, headers=headers, timeout=10)
            print(f"  状态码: {response.status_code}")
            print(f"  响应: {response.text[:500]}...")
            if response.status_code == 200:
                print("  ✅ 成功!")
                # 尝试解析响应
                try:
                    data = response.json()
                    print(f"  知识库数量: {len(data.get('data', []))}")
                except:
                    pass
        except Exception as e:
            print(f"  ❌ 请求失败: {str(e)}")

# 测试创建知识库
print("\n=== 测试创建知识库 ===")
test_kb_name = "测试知识库"
for auth_name, headers in auth_methods:
    print(f"\n使用{auth_name}认证:")
    for api_path in api_paths:
        try:
            url = f"{base_url}{api_path}"
            print(f"  尝试: {url}")
            data = {
                "name": test_kb_name,
                "description": "测试知识库"
            }
            response = requests.post(url, headers=headers, json=data, timeout=10)
            print(f"  状态码: {response.status_code}")
            print(f"  响应: {response.text[:500]}...")
            if response.status_code == 200:
                print("  ✅ 成功!")
        except Exception as e:
            print(f"  ❌ 请求失败: {str(e)}")

print("\n测试完成")
