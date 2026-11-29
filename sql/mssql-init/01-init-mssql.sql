IF DB_ID('$(APP_DB)') IS NULL
BEGIN
    DECLARE @create_db_sql nvarchar(max);
    SET @create_db_sql = N'CREATE DATABASE [' + REPLACE('$(APP_DB)', ']', ']]') + N']';
    EXEC (@create_db_sql);
END;
GO

IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = '$(BROKER_LOGIN)')
BEGIN
    DECLARE @create_login_sql nvarchar(max);
    SET @create_login_sql = N'CREATE LOGIN [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N'] WITH PASSWORD = ' + QUOTENAME('$(BROKER_PASSWORD)', '''') + N', CHECK_POLICY = ON';
    EXEC (@create_login_sql);
END;
ELSE
BEGIN
    DECLARE @alter_login_sql nvarchar(max);
    SET @alter_login_sql = N'ALTER LOGIN [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N'] WITH PASSWORD = ' + QUOTENAME('$(BROKER_PASSWORD)', '''');
    EXEC (@alter_login_sql);
END;
GO

DECLARE @grant_login_sql nvarchar(max);
SET @grant_login_sql = N'GRANT ALTER ANY LOGIN TO [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N']';
EXEC (@grant_login_sql);
GO

DECLARE @db_sql nvarchar(max);
SET @db_sql = N'
USE [' + REPLACE('$(APP_DB)', ']', ']]') + N'];

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = ' + QUOTENAME('$(BROKER_LOGIN)', '''') + N')
BEGIN
    CREATE USER [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N'] FOR LOGIN [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N'];
END;

BEGIN TRY
    ALTER ROLE db_owner ADD MEMBER [' + REPLACE('$(BROKER_LOGIN)', ']', ']]') + N'];
END TRY
BEGIN CATCH
    IF ERROR_NUMBER() NOT IN (15023, 15151)
        THROW;
END CATCH;
';
EXEC (@db_sql);
GO