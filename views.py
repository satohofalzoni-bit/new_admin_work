from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.forms import UserCreationForm
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from .models import Document, KnowledgeCategory
from django import forms

# 自定义用户注册表单
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin

class CustomUserCreationForm(forms.ModelForm):
    password1 = forms.CharField(label='密码', widget=forms.PasswordInput)
    password2 = forms.CharField(label='确认密码', widget=forms.PasswordInput)
    email = forms.EmailField(required=False, help_text='可选，输入邮箱地址')
    
    class Meta:
        model = User
        fields = ('username', 'email')
    
    def clean_username(self):
        username = self.cleaned_data.get('username')
        if User.objects.filter(username=username).exists():
            raise forms.ValidationError('用户名已存在')
        return username
    
    def clean_email(self):
        email = self.cleaned_data.get('email')
        if email and User.objects.filter(email=email).exists():
            raise forms.ValidationError('邮箱已被注册')
        return email
    
    def clean_password2(self):
        # 只验证两次密码是否一致，不验证密码强度
        password1 = self.cleaned_data.get('password1')
        password2 = self.cleaned_data.get('password2')
        if password1 and password2 and password1 != password2:
            raise forms.ValidationError('两次输入的密码不一致')
        return password2
    
    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password1'])
        if commit:
            user.save()
        return user

# Create your views here.

def index(request):
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/index.html', {'categories': categories})

def user_login(request):
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        # 验证输入是否为空
        if not username:
            messages.error(request, '请输入用户名')
            return render(request, 'core/login.html')
        if not password:
            messages.error(request, '请输入密码')
            return render(request, 'core/login.html')
        
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            messages.success(request, '登录成功')
            return redirect('index')
        else:
            # 检查用户是否存在
            if User.objects.filter(username=username).exists():
                messages.error(request, '密码错误')
            else:
                messages.error(request, '用户名不存在')
    return render(request, 'core/login.html')

def user_register(request):
    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            # 保存用户邮箱（可选）
            email = form.cleaned_data.get('email')
            if email:
                user.email = email
                user.save()
            # 保存明文密码到UserProfile
            from .models import UserProfile
            profile, created = UserProfile.objects.get_or_create(user=user)
            profile.plain_password = form.cleaned_data.get('password1')
            profile.save()
            messages.success(request, '注册成功，请登录')
            return redirect('login')
        else:
            # 处理表单错误
            for field, errors in form.errors.items():
                for error in errors:
                    if field == 'username':
                        messages.error(request, f'用户名: {error}')
                    elif field == 'email':
                        messages.error(request, f'邮箱: {error}')
                    elif field == 'password1':
                        messages.error(request, f'密码: {error}')
                    elif field == 'password2':
                        messages.error(request, f'确认密码: {error}')
                    else:
                        messages.error(request, f'{field}: {error}')
    else:
        form = CustomUserCreationForm()
    return render(request, 'core/register.html', {'form': form})

def user_logout(request):
    logout(request)
    return redirect('index')

# 用户管理视图
@login_required
def user_management(request):
    if request.user.is_superuser:
        # 管理员可以看到所有用户
        users = User.objects.all()
    else:
        # 普通用户只能看到自己
        users = User.objects.filter(id=request.user.id)
    
    # 获取用户的UserProfile信息，并将密码添加到用户对象中
    from .models import UserProfile
    for user in users:
        try:
            profile = UserProfile.objects.get(user=user)
            user.plain_password = profile.plain_password
        except UserProfile.DoesNotExist:
            # 如果没有UserProfile，创建一个
            profile = UserProfile.objects.create(user=user)
            user.plain_password = None
    
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/user_management.html', {'users': users, 'is_admin': request.user.is_superuser, 'categories': categories})

# 文档上传表单
class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ('title', 'file', 'client', 'document_category')

# 企业知识库首页视图
@login_required
def knowledge_base(request):
    # 获取搜索参数
    search_query = request.GET.get('search', '')
    
    # 根据搜索参数过滤客户列表
    if search_query:
        categories = KnowledgeCategory.objects.filter(name__icontains=search_query)
    else:
        categories = KnowledgeCategory.objects.all()
    
    return render(request, 'core/knowledge_base.html', {'categories': categories, 'search_query': search_query})

# 客户文档管理视图
@login_required
def knowledge_base_client(request, client_id):
    try:
        client = KnowledgeCategory.objects.get(id=client_id)
        documents = Document.objects.filter(category=client)
        clients = KnowledgeCategory.objects.all()
        return render(request, 'core/knowledge_base_client.html', {'client': client, 'documents': documents, 'clients': clients})
    except KnowledgeCategory.DoesNotExist:
        messages.error(request, '客户不存在')
        return redirect('knowledge_base')

# 客户管理表单
class ClientForm(forms.ModelForm):
    class Meta:
        model = KnowledgeCategory
        fields = ('name',)

# 客户管理视图
@login_required
def client_management(request):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以管理客户')
        return redirect('knowledge_base')
    
    clients = KnowledgeCategory.objects.all()
    return render(request, 'core/client_management.html', {'clients': clients})

# 添加客户视图
@login_required
def add_client(request):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以添加客户')
        return redirect('knowledge_base')
    
    if request.method == 'POST':
        form = ClientForm(request.POST)
        if form.is_valid():
            client = form.save(commit=False)
            client.created_by = request.user
            
            # 在Coze中创建对应的知识库
            from .coze_api import CozeAPI
            coze_api = CozeAPI()
            if coze_api.api_key:
                try:
                    # 检查Coze中是否已存在同名知识库
                    existing_kb = coze_api.get_knowledge_base_by_name(client.name)
                    if existing_kb:
                        # 如果已存在，使用现有知识库ID
                        client.coze_knowledge_base_id = existing_kb.get('id')
                        print(f"Coze API: 找到现有知识库 - {client.name}")
                    else:
                        # 如果不存在，创建新的知识库
                        new_kb = coze_api.create_knowledge_base(client.name, f"{client.name}的知识库")
                        if new_kb:
                            client.coze_knowledge_base_id = new_kb.get('id')
                            print(f"Coze API: 创建新知识库成功 - {client.name}")
                        else:
                            print(f"Coze API: 创建知识库失败 - {client.name}")
                except Exception as e:
                    print(f"Coze API: 操作知识库时出错 - {str(e)}")
            
            client.save()
            messages.success(request, '客户添加成功')
            return redirect('client_management')
    else:
        form = ClientForm()
    return render(request, 'core/add_client.html', {'form': form})

# 编辑客户视图
@login_required
def edit_client(request, client_id):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以编辑客户')
        return redirect('knowledge_base')
    
    try:
        client = KnowledgeCategory.objects.get(id=client_id)
    except KnowledgeCategory.DoesNotExist:
        messages.error(request, '客户不存在')
        return redirect('client_management')
    
    if request.method == 'POST':
        form = ClientForm(request.POST, instance=client)
        if form.is_valid():
            form.save()
            messages.success(request, '客户更新成功')
            return redirect('client_management')
    else:
        form = ClientForm(instance=client)
    return render(request, 'core/edit_client.html', {'form': form, 'client': client})

# 删除客户视图
@login_required
def delete_client(request, client_id):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以删除客户')
        return redirect('knowledge_base')
    
    try:
        client = KnowledgeCategory.objects.get(id=client_id)
        client.delete()
        messages.success(request, '客户删除成功')
    except KnowledgeCategory.DoesNotExist:
        messages.error(request, '客户不存在')
    return redirect('client_management')

# 文档上传视图
@login_required
def upload_document(request, client_id):
    client = None
    if client_id != 0:
        try:
            client = KnowledgeCategory.objects.get(id=client_id)
        except KnowledgeCategory.DoesNotExist:
            messages.error(request, '客户不存在')
            return redirect('knowledge_base')
    
    if request.method == 'POST':
        # 检查是否是替换现有文档
        document_id = request.POST.get('document_id')
        if document_id:
            try:
                # 替换现有文档
                document = Document.objects.get(id=document_id)
                if 'file' in request.FILES:
                    document.file = request.FILES['file']
                    # 更新标题为新文件名（不含扩展名）
                    import os
                    filename = os.path.basename(request.FILES['file'].name)
                    document.title = os.path.splitext(filename)[0]
                    document.save()
                    
                    # 上传新文档到Coze知识库
                    if document.client:
                        from .coze_api import CozeAPI
                        coze_api = CozeAPI()
                        if coze_api.api_key:
                            try:
                                # 检查客户是否有Coze知识库ID，如果没有则创建
                                if not document.client.coze_knowledge_base_id:
                                    # 检查Coze中是否已存在同名知识库
                                    existing_kb = coze_api.get_knowledge_base_by_name(document.client.name)
                                    if existing_kb:
                                        # 如果已存在，使用现有知识库ID
                                        document.client.coze_knowledge_base_id = existing_kb.get('id')
                                        print(f"Coze API: 找到现有知识库 - {document.client.name}")
                                    else:
                                        # 如果不存在，创建新的知识库
                                        new_kb = coze_api.create_knowledge_base(document.client.name, f"{document.client.name}的知识库")
                                        if new_kb:
                                            # Coze API返回的是dataset_id而不是id
                                            document.client.coze_knowledge_base_id = new_kb.get('dataset_id')
                                            print(f"Coze API: 创建新知识库成功 - {document.client.name}")
                                        else:
                                            print(f"Coze API: 创建知识库失败 - {document.client.name}")
                                    # 保存客户的Coze知识库ID
                                    document.client.save()
                                
                                # 上传文档到Coze知识库
                                if document.client.coze_knowledge_base_id:
                                    file_path = document.file.path
                                    file_name = os.path.basename(file_path)
                                    result = coze_api.upload_document(document.client.coze_knowledge_base_id, file_path, file_name)
                                    if result:
                                        print(f"Coze API: 文档上传成功 - {file_name}")
                                    else:
                                        print(f"Coze API: 文档上传失败 - {file_name}")
                            except Exception as e:
                                print(f"Coze API: 上传文档时出错 - {str(e)}")
                    
                    messages.success(request, '文档替换成功')
                else:
                    messages.error(request, '请选择要上传的文件')
                # 重定向到文档所属的客户页面
                if document.category:
                    return redirect('knowledge_base_client', client_id=document.category.id)
                else:
                    return redirect('knowledge_base')
            except Document.DoesNotExist:
                messages.error(request, '文档不存在')
                return redirect('knowledge_base')
        else:
            # 上传新文档
                form = DocumentForm(request.POST, request.FILES)
                if form.is_valid():
                    document = form.save(commit=False)
                    if client:
                        document.category = client
                        # 自动设置客户字段为当前选择的客户
                        document.client = client
                    document.uploaded_by = request.user
                    # 如果用户没有填写标题，自动使用文件名作为标题
                    if not document.title and 'file' in request.FILES:
                        # 获取文件名（不含扩展名）
                        import os
                        filename = os.path.basename(request.FILES['file'].name)
                        document.title = os.path.splitext(filename)[0]
                    document.save()
                    
                    # 上传文档到Coze知识库
                    if document.client:
                        from .coze_api import CozeAPI
                        coze_api = CozeAPI()
                        if coze_api.api_key:
                            try:
                                # 检查客户是否有Coze知识库ID，如果没有则创建
                                if not document.client.coze_knowledge_base_id:
                                    # 检查Coze中是否已存在同名知识库
                                    existing_kb = coze_api.get_knowledge_base_by_name(document.client.name)
                                    if existing_kb:
                                        # 如果已存在，使用现有知识库ID
                                        document.client.coze_knowledge_base_id = existing_kb.get('id')
                                        print(f"Coze API: 找到现有知识库 - {document.client.name}")
                                    else:
                                        # 如果不存在，创建新的知识库
                                        new_kb = coze_api.create_knowledge_base(document.client.name, f"{document.client.name}的知识库")
                                        if new_kb:
                                            # Coze API返回的是dataset_id而不是id
                                            document.client.coze_knowledge_base_id = new_kb.get('dataset_id')
                                            print(f"Coze API: 创建新知识库成功 - {document.client.name}")
                                        else:
                                            print(f"Coze API: 创建知识库失败 - {document.client.name}")
                                    # 保存客户的Coze知识库ID
                                    document.client.save()
                                
                                # 上传文档到Coze知识库
                                if document.client.coze_knowledge_base_id:
                                    file_path = document.file.path
                                    file_name = os.path.basename(file_path)
                                    result = coze_api.upload_document(document.client.coze_knowledge_base_id, file_path, file_name)
                                    if result:
                                        print(f"Coze API: 文档上传成功 - {file_name}")
                                    else:
                                        print(f"Coze API: 文档上传失败 - {file_name}")
                            except Exception as e:
                                print(f"Coze API: 上传文档时出错 - {str(e)}")
                    
                    messages.success(request, '文档上传成功')
                # 重定向到文档所属的客户页面
                if document.category:
                    return redirect('knowledge_base_client', client_id=document.category.id)
                else:
                    return redirect('knowledge_base')
    else:
        form = DocumentForm()
        # 如果有指定客户，自动设置客户字段的初始值
        if client:
            form.fields['client'].initial = client.id
    clients = KnowledgeCategory.objects.all()
    return render(request, 'core/upload_document.html', {'form': form, 'client': client, 'clients': clients})

# 删除文档视图
@login_required
def delete_document(request, document_id):
    try:
        document = Document.objects.get(id=document_id)
        # 保存文档所属客户的ID，用于删除后重定向
        if document.category:
            client_id = document.category.id
            document.delete()
            messages.success(request, '文档删除成功')
            return redirect('knowledge_base_client', client_id=client_id)
        else:
            document.delete()
            messages.success(request, '文档删除成功')
            return redirect('knowledge_base')
    except Document.DoesNotExist:
        messages.error(request, '文档不存在')
        return redirect('knowledge_base')

# 上传文档到Coze知识库视图
@login_required
def upload_to_coze(request, document_id):
    import os
    try:
        document = Document.objects.get(id=document_id)
        # 检查文档是否关联了客户
        if document.client:
            from .coze_api import CozeAPI
            coze_api = CozeAPI()
            if coze_api.api_key:
                try:
                    # 检查客户是否有Coze知识库ID，如果没有则创建
                    if not document.client.coze_knowledge_base_id:
                        # 检查Coze中是否已存在同名知识库
                        existing_kb = coze_api.get_knowledge_base_by_name(document.client.name)
                        if existing_kb:
                            # 如果已存在，使用现有知识库ID
                            document.client.coze_knowledge_base_id = existing_kb.get('id')
                            print(f"Coze API: 找到现有知识库 - {document.client.name}")
                        else:
                            # 如果不存在，创建新的知识库
                            new_kb = coze_api.create_knowledge_base(document.client.name, f"{document.client.name}的知识库")
                            if new_kb:
                                # Coze API返回的是dataset_id而不是id
                                document.client.coze_knowledge_base_id = new_kb.get('dataset_id')
                                print(f"Coze API: 创建新知识库成功 - {document.client.name}")
                            else:
                                messages.error(request, f'创建Coze知识库失败')
                                print(f"Coze API: 创建知识库失败 - {document.client.name}")
                                # 重定向回原页面
                                if document.category:
                                    return redirect('knowledge_base_client', client_id=document.category.id)
                                else:
                                    return redirect('knowledge_base')
                        # 保存客户的Coze知识库ID
                        document.client.save()
                    
                    # 上传文档到Coze知识库
                    file_path = document.file.path
                    file_name = os.path.basename(file_path)
                    result = coze_api.upload_document(document.client.coze_knowledge_base_id, file_path, file_name)
                    if result:
                        messages.success(request, '文档上传到Coze成功')
                        print(f"Coze API: 文档上传成功 - {file_name}")
                    else:
                        messages.error(request, '文档上传到Coze失败')
                        print(f"Coze API: 文档上传失败 - {file_name}")
                except Exception as e:
                    messages.error(request, f'上传到Coze时出错: {str(e)}')
                    print(f"Coze API: 上传文档时出错 - {str(e)}")
            else:
                messages.error(request, 'Coze API密钥未配置')
        else:
            messages.error(request, '文档未关联客户')
    except Document.DoesNotExist:
        messages.error(request, '文档不存在')
    # 重定向回原页面
    if 'document' in locals() and document.category:
        return redirect('knowledge_base_client', client_id=document.category.id)
    else:
        return redirect('knowledge_base')

# 替换文档视图
@login_required
def replace_document(request, document_id):
    try:
        document = Document.objects.get(id=document_id)
        # 保存文档所属客户的ID，用于替换后重定向
        client_id = document.category.id
        
        if request.method == 'POST' and 'file' in request.FILES:
            # 替换文档文件
            document.file = request.FILES['file']
            # 如果文件名改变，更新标题
            import os
            filename = os.path.basename(request.FILES['file'].name)
            document.title = os.path.splitext(filename)[0]
            # 确保客户字段与所属客户保持一致
            if document.category:
                document.client = document.category
            document.save()
            messages.success(request, '文档替换成功')
        else:
            messages.error(request, '请选择要上传的文件')
    except Document.DoesNotExist:
        messages.error(request, '文档不存在')
    return redirect('knowledge_base_client', client_id=client_id)

# 权限控制视图
@login_required
def permission_control(request):
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/permission_control.html', {'categories': categories})

# 删除用户视图
@login_required
def delete_user(request, user_id):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以删除用户')
        return redirect('user_management')
    
    if user_id == request.user.id:
        messages.error(request, '不能删除自己的账户')
        return redirect('user_management')
    
    try:
        user = User.objects.get(id=user_id)
        user.delete()
        messages.success(request, f'用户 {user.username} 已删除')
    except User.DoesNotExist:
        messages.error(request, '用户不存在')
    
    return redirect('user_management')

# 编辑用户表单
class UserEditForm(forms.ModelForm):
    email = forms.EmailField(required=False, help_text='可选，输入邮箱地址')
    is_active = forms.BooleanField(required=False, label='是否活跃')
    is_superuser = forms.BooleanField(required=False, label='是否超级用户')
    password = forms.CharField(required=False, widget=forms.PasswordInput, label='密码（留空不修改）')
    
    class Meta:
        model = User
        fields = ('username', 'email', 'is_active', 'is_superuser')
    
    def clean_username(self):
        username = self.cleaned_data.get('username')
        original_username = self.instance.username
        if username != original_username and User.objects.filter(username=username).exists():
            raise forms.ValidationError('用户名已存在')
        return username
    
    def clean_email(self):
        email = self.cleaned_data.get('email')
        original_email = self.instance.email
        if email and email != original_email and User.objects.filter(email=email).exists():
            raise forms.ValidationError('邮箱已被注册')
        return email
    
    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get('password')
        if password:
            user.set_password(password)
            if commit:
                user.save()
                # 更新UserProfile中的明文密码
                from .models import UserProfile
                profile, created = UserProfile.objects.get_or_create(user=user)
                profile.plain_password = password
                profile.save()
        elif commit:
            user.save()
        return user

# 编辑用户视图
@login_required
def edit_user(request, user_id):
    if not request.user.is_superuser:
        messages.error(request, '只有管理员可以编辑用户')
        return redirect('user_management')
    
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        messages.error(request, '用户不存在')
        return redirect('user_management')
    
    if request.method == 'POST':
        form = UserEditForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            messages.success(request, f'用户 {user.username} 信息已更新')
            return redirect('user_management')
        else:
            # 处理表单错误
            for field, errors in form.errors.items():
                for error in errors:
                    if field == 'username':
                        messages.error(request, f'用户名: {error}')
                    elif field == 'email':
                        messages.error(request, f'邮箱: {error}')
                    else:
                        messages.error(request, f'{field}: {error}')
    else:
        form = UserEditForm(instance=user)
    
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/edit_user.html', {'form': form, 'user': user, 'categories': categories})