"""Saves and loads traveller profiles in Azure Table Storage.

One row per traveller: PartitionKey = user id, RowKey = "profile".
Sign-in uses your Azure login (az login) by default. For local testing with the Azurite
emulator, set AZURE_STORAGE_CONNECTION_STRING instead.
"""
import os
import re

from azure.core.exceptions import ResourceNotFoundError
from azure.data.tables import TableServiceClient, UpdateMode
from azure.identity import AzureCliCredential

from models import UserProfile

TABLE_NAME = "TravellerProfiles"
PROFILE_FIELDS = ["display_name", "home_city", "preferred_airline", "seat_preference"]


def clean_user_id(user_id: str) -> str:
    """Table Storage keys can't contain / \\ # ? or control characters."""
    return re.sub(r"[/\\#?\x00-\x1f\x7f]", "", (user_id or "").strip().lower())


class ProfileStore:
    def __init__(self):
        connection_string = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
        if connection_string:
            service = TableServiceClient.from_connection_string(connection_string)
        else:
            service = TableServiceClient(
                endpoint=os.environ["AZURE_STORAGE_TABLE_ENDPOINT"],
                credential=AzureCliCredential(process_timeout=30),
            )
        self.table = service.create_table_if_not_exists(TABLE_NAME)

    def get(self, user_id: str) -> UserProfile:
        """Return the saved profile, or an empty one for a new traveller."""
        user_id = clean_user_id(user_id)
        try:
            row = self.table.get_entity(partition_key=user_id, row_key="profile")
        except ResourceNotFoundError:
            return UserProfile(user_id=user_id)
        return UserProfile(user_id=user_id, **{f: row.get(f) for f in PROFILE_FIELDS})

    def save(self, profile: UserProfile) -> None:
        row = {"PartitionKey": clean_user_id(profile.user_id), "RowKey": "profile"}
        row.update({f: getattr(profile, f) for f in PROFILE_FIELDS if getattr(profile, f) is not None})
        self.table.upsert_entity(row, mode=UpdateMode.REPLACE)