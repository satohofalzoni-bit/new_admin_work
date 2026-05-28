import os
import sys

# 添加项目路径
sys.path.append(os.path.join(os.path.dirname(__file__), 'admin_system'))

# 设置Django环境
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'admin_system.settings')
import django
django.setup()

from core.coze_api import CozeAPI

# 测试Coze API功能
def test_coze_api():
    print("=== 测试Coze API功能 ===")
    
    # 初始化CozeAPI
    coze_api = CozeAPI()
    
    # 测试1: 检查API密钥格式
    print("\n测试1: 检查API密钥格式")
    if coze_api.api_key.startswith('cz-'):
        print("OK API密钥格式正确")
    else:
        print("ERROR API密钥格式不正确，应该以'cz-'开头")
    
    # 测试2: 获取知识库列表
    print("\n测试2: 获取知识库列表")
    knowledge_bases = coze_api.get_knowledge_bases()
    if knowledge_bases:
        print(f"OK 成功获取知识库列表，共 {len(knowledge_bases.get('data', []))} 个知识库")
    else:
        print("ERROR 获取知识库列表失败")
    
    # 测试3: 创建知识库
    print("\n测试3: 创建知识库")
    test_kb_name = "测试知识库"
    new_kb = coze_api.create_knowledge_base(test_kb_name, "用于测试的知识库")
    if new_kb and 'id' in new_kb:
        print(f"OK 成功创建知识库，ID: {new_kb['id']}")
        kb_id = new_kb['id']
        
        # 测试4: 上传文档
        print("\n测试4: 上传文档")
        test_file_path = os.path.join('admin_system', 'media', 'documents', '海贝儿儿童乐园设备业务专属知识库_1.pdf')
        if os.path.exists(test_file_path):
            file_name = os.path.basename(test_file_path)
            result = coze_api.upload_document(kb_id, test_file_path, file_name)
            if result:
                print("OK 成功上传文档")
            else:
                print("ERROR 上传文档失败")
        else:
            print(f"ERROR 测试文件不存在: {test_file_path}")
    else:
        print("ERROR 创建知识库失败")
    
    print("\n=== 测试完成 ===")

if __name__ == "__main__":
    test_coze_api()