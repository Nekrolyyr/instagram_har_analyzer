# Purpose
This Python Script is part of a Data analyze Pipeline with the goal to extract data from a Browser Capture .HAR file 
and convert it into a high quality browsable data source on which analysis can be done like network analysis, statistics
and similar.

The Data has been Captured in Instagram therefore it contains all calls the application made to its BE do load data to 
be displayed to the User. This Data will be extracted and converted into usable Data.

User Actions captured here are all based on Profiles, Posts, Reels and likes and Comments, reposts on Content as well as
Follower information of Profiles.

# Architecture
Since these Files are very large and contain a lot of information not needed by the end the Data Pipeline is split in 
three steps:

### 1. Ingestion
During Ingestion the *.har Files in the "/source" Folder are traversed initially filtered and converted to a useful 
Data Frame. An Initial Filtering step only converts Application Data actually used by the Instagram Application, 
no Images, Audio, Video. No Session management or Login information. No tracker or advertisement Information.

This step can be run multiple times, on multiple files and independently of the rest. It will create output files 
usefully fot the data structure and further analysis. The step also filters duplicates already in the output directory 
of the step.
//TODO Define usefully db structure and filetype that is efficient in traversal and lookup for duplicates

### 2. Filtering
The filtering step is supposed to reduce the data coming from the ingestion's step further andf only keep data Fames 
that are actually useful for the analysis. This step is based on a Modular Ruleset tailored to specific Calls the 
Application has made. This ruleset is labeled and understandable in the code in order for adjustments to be made easily.
For Filtering the Target URL und the Response is most useful.

The following Information are useful for analyse and will pass the filter:
- Profile information like Followers (names and Ids), Follows(names and Ids), Reposts
- Post information like authors, Amount of likes, liking users (names and ids), Comments, Commenting users (names and id), reposts
- Reel Content information
- Reel Comment Information
- Comment updates and fetches
- Liking Users Updates and Fetches
- Further calls adding to the context of others user interactions

The current users interactions are not relevant.

//TODO Analyse dataFrames to create useful filers that fulfill these criteria

### Data Frame
A Data Frame is an artefact of a useful network call. It contains Information about the Call and its response as json. 
An initial categorisation of the Call is part of this specifically which api the call wet to and other usefully for 
further analysis and to stop duplicates like a hash. 

//TODO Defile Data structure of the DataFrame

### 3. Data Restructure
In the last step the Data Frames are removed and only the data is used and liked up to a structured browsable data ocean.
This step is highly context sensitive since labels and ids have to be interpreted to fulfill its correctly. Multiple 
Frames have to be joined together to create a full Data Set.

The output of this step is saved to a easy browsable database by further tools that run analysis on it. The following 
Information is contained on a row basis:
Profile: Follower ids, Follows Ids, Repost Ids
Post/Reels: Authors, Likes, Like user Ids, Comments, Comment user Id, Repost user Ids
//TODO: Define Data Structure useful for the data at hand
