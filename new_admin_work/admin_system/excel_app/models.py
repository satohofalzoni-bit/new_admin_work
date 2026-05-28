from django.db import models


class ExcelUpload(models.Model):
    client = models.ForeignKey(
        'core.KnowledgeCategory',
        on_delete=models.PROTECT,
        related_name='excel_uploads',
        verbose_name='客户',
        null=True,
        blank=True,
    )
    file = models.FileField(upload_to='excel_files/')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    processed = models.BooleanField(default=False)
    column_headers = models.JSONField(default=list, blank=True, verbose_name='表头列名')

    def __str__(self):
        return f"{self.file.name} - {self.uploaded_at}"


class ExcelUploadRow(models.Model):
    """上传 Excel 解析后的行数据，可在网页上编辑、删除。"""

    excel_upload = models.ForeignKey(
        ExcelUpload,
        on_delete=models.CASCADE,
        related_name='table_rows',
    )
    row_order = models.PositiveIntegerField(default=1, verbose_name='行号')
    data = models.JSONField(default=dict, verbose_name='行数据')

    class Meta:
        ordering = ['row_order', 'id']
        verbose_name = 'Excel 表格行'
        verbose_name_plural = 'Excel 表格行'

    def __str__(self):
        return f'upload {self.excel_upload_id} row {self.row_order}'


class Article(models.Model):
    excel_upload = models.ForeignKey(ExcelUpload, on_delete=models.CASCADE, related_name='articles')
    row_number = models.IntegerField()
    input_data = models.JSONField()
    generated_article = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, default='success')
    error_message = models.TextField(blank=True, null=True)
    
    def __str__(self):
        return f"Row {self.row_number} - {self.excel_upload.file.name}"

    @property
    def article_url(self):
        """从生文结果中解析可点击的外部文章链接。"""
        if self.status != 'success' or not self.generated_article:
            return ''
        from excel_app.services import extract_article_http_link
        return extract_article_http_link(self.generated_article) or ''


class DeepSeekArticle(models.Model):
    excel_upload = models.ForeignKey(ExcelUpload, on_delete=models.CASCADE, related_name='deepseek_articles')
    row_number = models.IntegerField()
    input_data = models.JSONField(default=dict)
    local_doc_ids = models.JSONField(default=list, blank=True)
    prompt = models.ForeignKey(
        'CopywritingPrompt',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deepseek_articles',
        verbose_name='提示词',
    )
    article_text = models.TextField(blank=True)
    docx_file = models.FileField(upload_to='deepseek_articles/', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, default='success')
    error_message = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'DeepSeek Row {self.row_number} - upload {self.excel_upload_id}'

    def knowledge_doc_titles(self):
        from core.models import Document

        ids = self.local_doc_ids or []
        if not ids:
            return []
        docs = Document.objects.filter(id__in=ids)
        by_id = {d.id: d.document_display_name for d in docs}
        return [by_id.get(i) or f'文档#{i}' for i in ids]

    @property
    def client(self):
        upload = self.excel_upload
        return upload.client if upload else None


class RewriteCopywriting(models.Model):
    """仿写文案记录。"""

    client = models.ForeignKey(
        'core.KnowledgeCategory',
        on_delete=models.PROTECT,
        related_name='rewrite_copywritings',
        verbose_name='客户',
    )
    source_url = models.URLField(max_length=500, verbose_name='仿写链接')
    knowledge_doc_ids = models.JSONField(default=list, blank=True, verbose_name='知识库文档 ID')
    prompt = models.ForeignKey(
        'CopywritingPrompt',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='rewrite_copywritings',
        verbose_name='提示词',
    )
    article_text = models.TextField(blank=True, verbose_name='仿写正文')
    docx_file = models.FileField(upload_to='rewrite_copywriting/', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, default='success')
    error_message = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='创建人',
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = '仿写文案'
        verbose_name_plural = '仿写文案'

    def __str__(self):
        return f'仿写 {self.client_id} - {self.source_url[:40]}'

    def knowledge_doc_titles(self):
        from core.models import Document

        if not self.knowledge_doc_ids:
            return []
        docs = Document.objects.filter(id__in=self.knowledge_doc_ids)
        by_id = {d.id: d.document_display_name for d in docs}
        return [by_id.get(i) or f'文档#{i}' for i in self.knowledge_doc_ids]


class CopywritingPrompt(models.Model):
    """文案生成提示词。"""

    FIELD_TYPE_ORIGINAL = '原创'
    FIELD_TYPE_REWRITE = '仿写'
    FIELD_TYPE_CHOICES = [
        (FIELD_TYPE_ORIGINAL, '原创'),
        (FIELD_TYPE_REWRITE, '仿写'),
    ]

    name = models.CharField(max_length=100, verbose_name='名称')
    field_type = models.CharField(
        max_length=20,
        choices=FIELD_TYPE_CHOICES,
        default=FIELD_TYPE_ORIGINAL,
        verbose_name='字段类型',
    )
    content = models.TextField(verbose_name='提示词内容')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='创建人',
    )

    class Meta:
        ordering = ['-updated_at', '-id']
        verbose_name = '提示词'
        verbose_name_plural = '提示词管理'

    def __str__(self):
        return self.name