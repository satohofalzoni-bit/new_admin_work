from django.contrib import admin
from .models import Product, Document, VideoOutput, VideoOutputImage

# Register your models here.

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'price', 'created_at', 'updated_at')
    search_fields = ('name', 'description')
    list_filter = ('created_at',)
    ordering = ('-created_at',)

@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('title', 'uploaded_by', 'uploaded_at')
    search_fields = ('title',)
    list_filter = ('uploaded_by', 'uploaded_at')
    ordering = ('-uploaded_at',)


class VideoOutputImageInline(admin.TabularInline):
    model = VideoOutputImage
    extra = 0


@admin.register(VideoOutput)
class VideoOutputAdmin(admin.ModelAdmin):
    list_display = (
        'subject',
        'client',
        'business',
        'return_video',
        'return_video_url',
        'created_by',
        'created_at',
    )
    list_filter = ('created_at', 'client')
    search_fields = ('subject', 'business', 'copy_text', 'client__name')
    ordering = ('-created_at',)
    inlines = (VideoOutputImageInline,)
