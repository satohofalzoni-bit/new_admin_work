from django.contrib import admin
from .models import ExcelUpload, ExcelUploadRow, Article, DeepSeekArticle, RewriteCopywriting, CopywritingPrompt


@admin.register(ExcelUpload)
class ExcelUploadAdmin(admin.ModelAdmin):
    list_display = ['file', 'client', 'uploaded_at', 'processed']
    list_filter = ['processed', 'uploaded_at', 'client']


class ExcelUploadRowInline(admin.TabularInline):
    model = ExcelUploadRow
    extra = 0
    fields = ['row_order', 'data']


ExcelUploadAdmin.inlines = [ExcelUploadRowInline]


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ['row_number', 'excel_upload', 'status', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['input_data', 'generated_article']


@admin.register(DeepSeekArticle)
class DeepSeekArticleAdmin(admin.ModelAdmin):
    list_display = ['row_number', 'excel_upload', 'prompt', 'status', 'created_at']
    list_filter = ['status', 'created_at']


@admin.register(RewriteCopywriting)
class RewriteCopywritingAdmin(admin.ModelAdmin):
    list_display = ['client', 'source_url', 'prompt', 'status', 'created_at']
    list_filter = ['status', 'created_at', 'client']
    search_fields = ['source_url', 'article_text']


@admin.register(CopywritingPrompt)
class CopywritingPromptAdmin(admin.ModelAdmin):
    list_display = ['name', 'field_type', 'created_by', 'updated_at', 'created_at']
    list_filter = ['field_type', 'created_at']
    search_fields = ['name', 'content']
    readonly_fields = ['created_at', 'updated_at']