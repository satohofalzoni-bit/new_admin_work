import os
import django

# 设置Django环境
os.chdir('admin_system')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'admin_system.settings')
django.setup()

from core.models import KnowledgeCategory, Document

print("检查客户和Coze知识库关联情况...")

# 检查所有客户
print("\n所有客户:")
customers = KnowledgeCategory.objects.all()
for customer in customers:
    print(f"客户名称: {customer.name}")
    print(f"Coze知识库ID: {customer.coze_knowledge_base_id}")
    print(f"是否关联知识库: {'是' if customer.coze_knowledge_base_id else '否'}")
    print()

# 检查所有文档
print("\n所有文档:")
documents = Document.objects.all()
for document in documents:
    print(f"文档标题: {document.title}")
    print(f"关联客户: {document.client.name if document.client else '无'}")
    print(f"客户知识库ID: {document.client.coze_knowledge_base_id if document.client else '无'}")
    print()

print("检查完成")
