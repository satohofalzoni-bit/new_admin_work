from django.db import models
from django.contrib.auth.models import User
from django.core.validators import FileExtensionValidator
from django.db.models.signals import post_save
from django.dispatch import receiver
import os

# 扩展用户模型，添加明文密码字段
class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    plain_password = models.CharField(max_length=128, blank=True, null=True, verbose_name='明文密码')
    phone = models.CharField(max_length=20, blank=True, default='', verbose_name='手机号')
    
    def __str__(self):
        return self.user.username
    
    class Meta:
        verbose_name = '用户资料'
        verbose_name_plural = '用户资料管理'

# 信号处理函数，当创建用户时自动创建UserProfile
@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance)

# Create your models here.

# 客户模型
class KnowledgeCategory(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name='客户名称')
    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, verbose_name='创建用户')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    staff_access_users = models.ManyToManyField(
        User,
        blank=True,
        related_name='staff_accessible_clients',
        verbose_name='分发权限用户',
        help_text='有权在「内容发布」中查看并操作该客户条目的普通用户；与客户为多对多。',
    )

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = '客户'
        verbose_name_plural = '客户管理'

class Product(models.Model):
    name = models.CharField(max_length=100, verbose_name='产品名称')
    description = models.TextField(verbose_name='产品描述')
    price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='产品价格')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    
    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name = '产品'
        verbose_name_plural = '产品管理'

class Document(models.Model):
    # 文档分类选项
    DOCUMENT_CATEGORY_CHOICES = [
        ('enterprise', '企业知识库'),
        ('business', '业务知识库'),
    ]
    
    title = models.CharField(max_length=200, verbose_name='文档标题')
    file = models.FileField(upload_to='documents/', verbose_name='上传文件')
    category = models.ForeignKey(KnowledgeCategory, on_delete=models.CASCADE, null=True, blank=True, verbose_name='所属客户')
    document_category = models.CharField(max_length=20, choices=DOCUMENT_CATEGORY_CHOICES, default='enterprise', verbose_name='文档分类')
    client = models.ForeignKey(KnowledgeCategory, on_delete=models.SET_NULL, blank=True, null=True, related_name='client_documents', verbose_name='客户')
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.CASCADE, verbose_name='上传用户')
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='上传时间')
    
    def __str__(self):
        return self.title

    @property
    def document_display_name(self):
        """知识库/下拉中展示的文档名称：优先「文档标题」，否则为上传文件名。"""
        title = (self.title or '').strip()
        if title:
            return title
        if getattr(self, 'file', None):
            try:
                name = self.file.name
                if name:
                    return os.path.basename(str(name))
            except (ValueError, OSError):
                pass
        return ''

    def coze_knowledge_base_name(self):
        """
        Coze 侧知识库名称。
        - 业务知识库：客户名 + 文档类型显示名（「业务知识库」）+ 文档标题，便于每份文档对应独立知识库。
          例如：「穿越火线」+「业务知识库」+「容器」→「穿越火线业务知识库容器」
        - 企业知识库：客户名 + 文档类型显示名，例如「海贝儿企业知识库」。
        """
        c = self.client or self.category
        if not c:
            return None
        cname = (c.name or '').strip()
        if not cname:
            return None
        cat_label = self.get_document_category_display()
        base = f'{cname}{cat_label}'
        if self.document_category == 'business':
            title = (self.title or '').strip()
            return f'{base}{title}' if title else base
        return base
    
    class Meta:
        verbose_name = '文档'
        verbose_name_plural = '文档管理'


class PublishPlatform(models.Model):
    """内容派发可选发布平台（管理员在页面「配置发布平台」中维护）。"""

    name = models.CharField(max_length=100, unique=True, verbose_name='平台名称')
    sort_order = models.PositiveIntegerField(default=0, verbose_name='排序')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = '发布平台选项'
        verbose_name_plural = '发布平台选项'
        ordering = ['sort_order', 'id']


class CustomerQuestion(models.Model):
    client = models.ForeignKey(
        KnowledgeCategory,
        on_delete=models.CASCADE,
        related_name='customer_questions',
        verbose_name='客户',
    )
    kb_category = models.CharField(
        max_length=20,
        choices=Document.DOCUMENT_CATEGORY_CHOICES,
        default='enterprise',
        verbose_name='知识库类型',
        help_text='与知识库文档类型一致：企业知识库 / 业务知识库',
    )
    business_product = models.TextField(verbose_name='业务/产品', blank=True, default='')
    question_text = models.TextField(verbose_name='问法示例', blank=True, default='')
    scope_dimension = models.TextField(verbose_name='涉及维度', blank=True, default='')
    scene_customer_type = models.TextField(verbose_name='场景/客群类型', blank=True, default='')
    customer_pain_focus = models.TextField(verbose_name='客户痛点/关注点', blank=True, default='')
    customer_search_direction = models.TextField(verbose_name='客户寻找方向', blank=True, default='')
    corpus_optimization_goal = models.TextField(verbose_name='语料内容优化目标', blank=True, default='')
    content_emphasis = models.TextField(verbose_name='内容侧重方向', blank=True, default='')
    corpus_writing_dimension = models.TextField(verbose_name='语料内容撰写维度', blank=True, default='')
    llm_prompt = models.TextField(verbose_name='大模型提示词', blank=True, default='')
    publish_platform = models.ForeignKey(
        PublishPlatform,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_questions',
        verbose_name='发布平台',
    )
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.CASCADE, verbose_name='上传用户')
    assigned_to = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_customer_questions',
        verbose_name='派发对象',
        help_text='管理员派发给普通用户后，该用户仅在「内容发布」中可见此条目。',
    )
    assigned_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='派发时间',
        help_text='管理员最近一次派发给员工的时间。',
    )
    admin_dispatch_locked = models.BooleanField(
        default=False,
        verbose_name='派发锁定（管理员编辑）',
        help_text='为 True 时管理员不可修改本条工作内容（含问法字段与发布文件等）；点击「修改工作内容」后可再编辑，再次「派发给员工」后锁定。',
    )
    publish_text_file = models.FileField(
        upload_to='cq_publish_text/%Y/%m/',
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=('pdf', 'doc', 'docx', 'txt', 'zip', 'rtf', 'ppt', 'pptx', 'xls', 'xlsx')
            )
        ],
        verbose_name='文本发布文件',
        help_text='本条内容派发对应的文本发布文件；员工在「内容发布」对应行下载。',
    )
    publish_video_file = models.FileField(
        upload_to='cq_publish_video/%Y/%m/',
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=('mp4', 'webm', 'mov', 'mpeg', 'avi', 'mkv')
            )
        ],
        verbose_name='视频发布文件',
        help_text='本条内容派发对应的视频发布文件；员工在「内容发布」对应行下载。',
    )
    work_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='工作时间',
        help_text='管理员为本条目设置的期望完成日期（年月日），保存在本条记录；派发给员工后，其在「内容发布」中所见为同一日期（只读）。',
    )
    copy_docx = models.FileField(
        upload_to='customer_question_copies/',
        blank=True,
        null=True,
        verbose_name='文案文档',
    )
    copy_name = models.CharField(max_length=255, blank=True, null=True, verbose_name='文案名称')
    staff_return_link = models.TextField(blank=True, default='', verbose_name='返回链接')
    staff_return_sample_image = models.FileField(
        upload_to='cq_staff_returns/%Y/%m/',
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=('jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp')
            )
        ],
        verbose_name='返回例图',
        help_text='员工上传的参考图片（常见图片格式）。',
    )
    staff_return_link_for_admin = models.TextField(
        blank=True,
        default='',
        verbose_name='返回链接（管理员可见快照）',
        help_text='员工点击「上传」后同步给管理员查看的链接文本。',
    )
    staff_return_sample_image_for_admin = models.FileField(
        upload_to='cq_staff_returns_admin/%Y/%m/',
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=('jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp')
            )
        ],
        verbose_name='返回例图（管理员可见快照）',
        help_text='员工点击「上传」后同步给管理员查看的例图。',
    )
    staff_returns_locked_for_edit = models.BooleanField(
        default=False,
        verbose_name='员工返回内容已锁定编辑',
        help_text='为 True 时员工不可修改返回链接/例图（工作副本），须先点「编辑」解锁；点「上传」将工作副本写入管理员快照并锁定。',
    )
    staff_returns_submitted_to_admin_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='员工返回已上传时间',
        help_text='员工在「内容发布」中点击「上传」同步给管理员的时间；从未上传则为空。',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    business_kb_document = models.ForeignKey(
        'Document',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='业务知识库文档',
        help_text='仅在选择「业务知识库」时有效：关联该客户在业务知识库下已上传的文档。',
    )

    def __str__(self):
        return f'{self.client.name}: {self.question_text[:20]}'

    def save(self, *args, **kwargs):
        # 界面不再编辑「知识库类型」：由是否关联业务知识库文档推导
        if self.business_kb_document_id:
            self.kb_category = 'business'
        else:
            self.kb_category = 'enterprise'
            self.business_kb_document_id = None
        super().save(*args, **kwargs)

    def coze_knowledge_base_name(self):
        """与 Document 一致：客户名 + 文档类型显示名，用于 Coze 知识库节点。"""
        if not self.client_id:
            return None
        cname = (self.client.name or '').strip()
        if not cname:
            return None
        return f'{cname}{self.get_kb_category_display()}'

    class Meta:
        verbose_name = '客户问法示例'
        verbose_name_plural = '内容派发'
        ordering = ['-work_date', '-id']


class VideoOutput(models.Model):
    """客户侧视频产出记录。"""

    client = models.ForeignKey(
        KnowledgeCategory,
        on_delete=models.CASCADE,
        related_name='video_outputs',
        verbose_name='客户',
    )
    subject = models.CharField(max_length=200, verbose_name='主题')
    business = models.CharField(max_length=500, blank=True, default='', verbose_name='业务')
    copy_text = models.TextField(blank=True, default='', verbose_name='文案')
    return_video = models.FileField(
        upload_to='video_output_returns/%Y/%m/',
        blank=True,
        null=True,
        verbose_name='返回视频',
    )
    return_video_url = models.CharField(
        max_length=2000,
        blank=True,
        default='',
        verbose_name='结果链接',
        help_text='工作流输出的页面或文件链接（如速推等需网页内下载的地址）',
    )
    created_by = models.ForeignKey('auth.User', on_delete=models.CASCADE, verbose_name='创建人')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    def __str__(self):
        return f'{self.client.name}: {self.subject}'

    class Meta:
        verbose_name = '视频产出'
        verbose_name_plural = '视频产出'
        ordering = ['-created_at']


class VideoOutputImage(models.Model):
    """单条产出下的图片，最多 9 张在业务层校验。"""

    video_output = models.ForeignKey(
        VideoOutput,
        on_delete=models.CASCADE,
        related_name='images',
        verbose_name='产出条目',
    )
    file = models.FileField(upload_to='video_output_images/%Y/%m/', verbose_name='图片')
    order = models.PositiveSmallIntegerField(default=0, verbose_name='顺序')

    class Meta:
        verbose_name = '视频产出图片'
        verbose_name_plural = '视频产出图片'
        ordering = ['order', 'id']


class MediaPublishRecord(models.Model):
    """媒体发布记录（费用统计与发布列表）。"""

    CHECK_UNCHECKED = 'unchecked'
    CHECK_OK = 'ok'
    CHECK_FAIL = 'fail'
    CHECK_STATUS_CHOICES = [
        (CHECK_UNCHECKED, '未检测'),
        (CHECK_OK, '正常'),
        (CHECK_FAIL, '失效'),
    ]

    client = models.ForeignKey(
        KnowledgeCategory,
        on_delete=models.PROTECT,
        related_name='media_publish_records',
        verbose_name='客户',
    )
    publish_date = models.DateField(verbose_name='发布日期')
    publish_media = models.CharField(max_length=200, verbose_name='发布媒体')
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='价格')
    backlink = models.URLField(max_length=500, blank=True, default='', verbose_name='反链')
    remark = models.TextField(blank=True, default='', verbose_name='备注')
    check_status = models.CharField(
        max_length=20,
        choices=CHECK_STATUS_CHOICES,
        default=CHECK_UNCHECKED,
        verbose_name='检测状态',
    )
    check_message = models.CharField(max_length=500, blank=True, default='', verbose_name='检测说明')
    checked_at = models.DateTimeField(null=True, blank=True, verbose_name='检测时间')
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='创建人',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    def __str__(self):
        return f'{self.client.name} · {self.publish_media} · {self.publish_date}'

    class Meta:
        verbose_name = '媒体发布记录'
        verbose_name_plural = '媒体发布记录'
        ordering = ['-publish_date', '-id']
