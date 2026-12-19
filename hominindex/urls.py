from django.urls import path
from . import views

app_name = 'hominindex'

urlpatterns = [
    # Home page
    path('', views.home, name='home'),
    
    # Character URLs
    path('characters/', views.CharacterListView.as_view(), name='character_list'),
    path('characters/<int:pk>/', views.CharacterDetailView.as_view(), name='character_detail'),

    # Character state URLs
    path('states/', views.CharacterStateListView.as_view(), name='state_list'),
    path('states/<int:pk>/', views.CharacterStateDetailView.as_view(), name='state_detail'),
    
    # Fossil URLs
    path('fossils/', views.FossilListView.as_view(), name='fossil_list'),
    path('fossils/<int:pk>/', views.FossilDetailView.as_view(), name='fossil_detail'),

    # Skeletal element URLs
    path('elements/', views.SkeletalElementListView.as_view(), name='element_list'),
    path('elements/<int:pk>/', views.SkeletalElementDetailView.as_view(), name='element_detail'),

    # Publication URLs
    path('publications/', views.PublicationListView.as_view(), name='publication_list'),
    path('publications/<int:pk>/', views.PublicationDetailView.as_view(), name='publication_detail'),
    
    # Browse and search
    path('browse-by-taxon/', views.browse_by_taxon, name='browse_by_taxon'),
    path('search/', views.search, name='search'),

    path('skeleton/', views.skeleton_view, name='skeleton_explorer'),
    path('api/bone/<str:uberon_id>/', views.bone_data, name='bone_data'),

    # Data downloads and About
    # PREPUBLICATION: data downloads hidden until publication. Uncomment these four lines to restore.
    # path('data/', views.downloads, name='downloads'),
    # path('data/hominindex.zip', views.download_bundle, name='download_bundle'),
    # path('data/<slug:name>.csv', views.download_table, name='download_table'),
    # path('data/matrix/<str:citation_key>.nex', views.download_matrix, name='download_matrix'),
    path('about/', views.about, name='about'),
]
