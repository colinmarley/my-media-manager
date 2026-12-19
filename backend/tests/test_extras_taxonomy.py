"""Tests for backend/services/extras_taxonomy.py"""

from services.extras_taxonomy import (
    CATEGORIES,
    CATEGORY_TO_FOLDER,
    FOLDER_TO_CATEGORY,
    EXTRA_FOLDER_NAMES,
    classify_extra_from_stem,
    classify_extra_category_from_stem,
    folder_for_category,
)


def test_every_category_has_a_folder_mapping():
    for category in CATEGORIES:
        assert category in CATEGORY_TO_FOLDER
        assert CATEGORY_TO_FOLDER[category]


def test_folder_to_category_is_a_true_inverse():
    for category, folder in CATEGORY_TO_FOLDER.items():
        if category == "blooper":
            continue  # filed under Jellyfin's "other", which reads back as other
        assert FOLDER_TO_CATEGORY[folder] == category
    assert FOLDER_TO_CATEGORY["bloopers"] == "blooper"


def test_all_canonical_folders_are_in_extra_folder_names():
    for folder in CATEGORY_TO_FOLDER.values():
        assert folder in EXTRA_FOLDER_NAMES
    # Uncategorized-but-recognized folders should also be present
    assert "extras" in EXTRA_FOLDER_NAMES
    assert "theme-music" in EXTRA_FOLDER_NAMES
    assert "backdrops" in EXTRA_FOLDER_NAMES


def test_folder_for_category_matches_the_table():
    assert folder_for_category("trailer") == "trailers"
    assert folder_for_category("deleted_scene") == "deleted scenes"
    assert folder_for_category("blooper") == "other"  # Jellyfin has no bloopers folder


def test_folder_for_category_unknown_returns_none():
    assert folder_for_category("not_a_real_category") is None


# ── classify_extra_from_stem ────────────────────────────────────────────────

def test_classify_exact_folder_name_match():
    assert classify_extra_from_stem("trailers") == "trailers"
    assert classify_extra_from_stem("deleted scenes") == "deleted scenes"


def test_classify_singular_variant_match():
    assert classify_extra_from_stem("trailer") == "trailers"
    assert classify_extra_from_stem("interview") == "interviews"


def test_classify_no_space_variant_match():
    assert classify_extra_from_stem("behindthescenes") == "behind the scenes"
    assert classify_extra_from_stem("deletedscenes") == "deleted scenes"


def test_classify_suffix_token_at_end_of_stem():
    assert classify_extra_from_stem("Movie Title-trailer") == "trailers"
    assert classify_extra_from_stem("Movie Title.deleted") == "deleted scenes"
    assert classify_extra_from_stem("Movie Title_featurette") == "featurettes"
    assert classify_extra_from_stem("Movie Title-blooper") == "bloopers"
    assert classify_extra_from_stem("Movie Title-gagreel") == "bloopers"


def test_classify_suffix_token_must_be_at_the_end():
    # "trailer" appears but not as a trailing token preceded by a separator
    assert classify_extra_from_stem("trailerpark") is None


def test_classify_no_match_returns_none():
    assert classify_extra_from_stem("Inception (2010)") is None
    assert classify_extra_from_stem("random_filename_123") is None


def test_classify_case_insensitive():
    assert classify_extra_from_stem("TRAILER") == "trailers"
    assert classify_extra_from_stem("Deleted Scenes") == "deleted scenes"


def test_classify_trailing_space_variants():
    assert classify_extra_from_stem("Movie Title trailer") == "trailers"
    assert classify_extra_from_stem("Movie Title sample") == "samples"


# ── classify_extra_category_from_stem ───────────────────────────────────────

def test_classify_category_returns_slug_not_folder():
    assert classify_extra_category_from_stem("trailer") == "trailer"
    assert classify_extra_category_from_stem("deleted scenes") == "deleted_scene"
    assert classify_extra_category_from_stem("behindthescenes") == "behind_the_scenes"


def test_classify_category_no_match_returns_none():
    assert classify_extra_category_from_stem("Inception (2010)") is None


def test_classify_category_uncategorized_folder_returns_none():
    # "extras"/"theme-music"/"backdrops" are recognized folders but have no
    # CATEGORY slug (see _UNCATEGORIZED_EXTRA_FOLDERS) — still needs review.
    assert classify_extra_category_from_stem("extras") is None
    assert classify_extra_category_from_stem("theme-music") is None


# -- the type-folder layout ---------------------------------------------------

import pytest

from services.extras_taxonomy import (
    CATEGORY_LABELS,
    clean_extra_name,
    default_extra_name,
    extra_relative_dir,
    numbered_name,
)
from services.library_path_parser import parse_library_relative


def test_every_category_has_a_label():
    assert list(CATEGORY_LABELS) == CATEGORIES
    assert default_extra_name("deleted_scene") == "Deleted Scene"
    assert default_extra_name(None) == "Extra"


def test_extra_folders_at_movie_series_and_season_level():
    assert extra_relative_dir("Movies/Heat (1995)", "featurette") == "Movies/Heat (1995)/featurettes"
    assert extra_relative_dir("TV Shows/Lost (2004)", "interview") == "TV Shows/Lost (2004)/interviews"
    assert extra_relative_dir("TV Shows/Lost (2004)", "deleted_scene", 2) == "TV Shows/Lost (2004)/Season 02/deleted scenes"
    assert extra_relative_dir("TV Shows/Lost (2004)/", "blooper", 0) == "TV Shows/Lost (2004)/Specials/other"
    with pytest.raises(ValueError):
        extra_relative_dir("Movies/Heat (1995)", "nonsense")


@pytest.mark.parametrize("category", CATEGORIES)
@pytest.mark.parametrize("title_dir, season, media_type, expected_season", [
    ("Movies/Heat (1995) [imdbid-tt0113277]", None, "movie", None),
    ("Documentaries/Free Solo (2018)", None, "documentary", None),
    ("TV Shows/Lost (2004) [imdbid-tt0411008]", None, "series", None),
    ("TV Shows/Lost (2004) [imdbid-tt0411008]", 3, "series", 3),
    ("TV Shows/Lost (2004) [imdbid-tt0411008]", 0, "series", 0),
])
def test_every_extras_path_reads_back_as_an_extra(category, title_dir, season, media_type, expected_season):
    # A free name, even one that looks like an episode code, stays an extra in its folder.
    for name in (default_extra_name(category), "Lost S01E01 Pilot Commentary", "Making Of 2"):
        parsed = parse_library_relative(f"{extra_relative_dir(title_dir, category, season)}/{name}.mkv")
        expected_category = "other" if category == "blooper" else category
        assert (parsed["media_type"], parsed["role"], parsed["extra_category"]) == (media_type, "extra", expected_category)
        assert (parsed["season_number"], parsed["episode_number"]) == (expected_season, None)


def test_names_are_cleaned_and_numbered():
    assert clean_extra_name("  Making: Of?  ") == "Making Of"
    assert clean_extra_name("Pilot / Commentary.mkv", ".mkv") == "Pilot - Commentary"
    assert clean_extra_name("...Gag Reel...") == "Gag Reel"
    for bad in ("", "  ", "?*:", ".", "x" * 151):
        with pytest.raises(ValueError):
            clean_extra_name(bad)
    assert numbered_name("Featurette", []) == "Featurette"
    assert numbered_name("Featurette", ["featurette", "FEATURETTE 2"]) == "Featurette 3"
