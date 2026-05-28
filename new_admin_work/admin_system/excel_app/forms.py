from django import forms
from core.models import KnowledgeCategory
from .models import ExcelUpload


class ExcelUploadForm(forms.ModelForm):
    client = forms.ModelChoiceField(
        queryset=KnowledgeCategory.objects.order_by('name'),
        empty_label='请选择客户',
        label='客户',
        required=True,
    )

    class Meta:
        model = ExcelUpload
        fields = ['client', 'file']
        widgets = {
            'file': forms.FileInput(attrs={
                'class': 'form-control',
                'accept': '.xlsx,.xls',
            }),
        }
